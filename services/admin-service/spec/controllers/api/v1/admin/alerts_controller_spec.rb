require 'rails_helper'

RSpec.describe Api::V1::Admin::AlertsController do
  let(:alert_secret) { 'test-alert-secret' }

  before do
    allow(ENV).to receive(:fetch).and_call_original
    allow(ENV).to receive(:fetch).with('ALERT_WEBHOOK_SECRET', nil).and_return(alert_secret)
    request.headers['X-Alert-Secret'] = alert_secret
    allow(AdminSettingsService).to receive(:auto_investigate_enabled?).and_return(true)
    allow(DevinSessionService).to receive(:create_session).and_return(nil)
  end

  def firing_alert(labels: {}, summary: 'File upload failed: a.txt')
    {
      status: 'firing',
      labels: {
        alertname: 'FileUploadFailed',
        severity: 'critical',
        affected_service: 'file-service'
      }.merge(labels),
      annotations: { summary: summary, description: summary }
    }
  end

  describe 'POST #ingest' do
    it 'creates an incident and triggers a Devin session' do
      post :ingest, params: { alerts: [firing_alert] }
      expect(response).to have_http_status(:ok)
      expect(Incident.count).to eq(1)
      expect(DevinSessionService).to have_received(:create_session).once
    end

    it 'dedupes repeated alerts for the same service by default' do
      post :ingest, params: { alerts: [firing_alert] }
      post :ingest, params: { alerts: [firing_alert] }
      expect(Incident.count).to eq(1)
    end

    it 'creates one incident per alert when dedup=false' do
      3.times do
        post :ingest, params: { alerts: [firing_alert(labels: { dedup: 'false' })] }
      end
      expect(Incident.count).to eq(3)
      expect(DevinSessionService).to have_received(:create_session).exactly(3).times
    end

    it 'creates a new incident with dedup=false even when one is already open' do
      post :ingest, params: { alerts: [firing_alert] }
      post :ingest, params: { alerts: [firing_alert(labels: { dedup: 'false' })] }
      expect(Incident.count).to eq(2)
    end

    it 'stops honoring dedup=false once a service hits ALERT_DEDUP_BYPASS_LIMIT recent incidents' do
      allow(ENV).to receive(:fetch).with('ALERT_DEDUP_BYPASS_LIMIT', '5').and_return('2')
      4.times do
        post :ingest, params: { alerts: [firing_alert(labels: { dedup: 'false' })] }
      end
      expect(Incident.count).to eq(2)
      expect(DevinSessionService).to have_received(:create_session).twice
    end

    it 'rejects payloads without an alerts array' do
      post :ingest, params: { foo: 'bar' }
      expect(response).to have_http_status(:bad_request)
    end

    it 'passes the reporter_email label through to the Slack notification' do
      allow(SlackNotifierService).to receive(:notify_incident)

      post :ingest, params: { alerts: [firing_alert(labels: { reporter_email: 'preston@example.com' })] }

      expect(SlackNotifierService).to have_received(:notify_incident)
        .with(hash_including(reporter_email: 'preston@example.com'))
    end

    it 'passes a nil reporter_email when the alert has no reporter label' do
      allow(SlackNotifierService).to receive(:notify_incident)

      post :ingest, params: { alerts: [firing_alert] }

      expect(SlackNotifierService).to have_received(:notify_incident)
        .with(hash_including(reporter_email: nil))
    end
  end

  describe 'alert secret' do
    def ingest_as_signed_in_user
      set_jwt_env(request, email: 'mallory@example.com', role: 'user')
      post :ingest, params: { alerts: [firing_alert(labels: { dedup: 'false' })] }
    end

    context 'when ALERT_WEBHOOK_SECRET is not configured' do
      let(:alert_secret) { nil }

      it 'rejects a signed-in user with no secret and creates no incident or session' do
        request.headers['X-Alert-Secret'] = nil
        ingest_as_signed_in_user
        expect(response).to have_http_status(:unauthorized)
        expect(Incident.count).to eq(0)
        expect(DevinSessionService).not_to have_received(:create_session)
      end

      it 'rejects a blank configured secret even when the header is blank too' do
        allow(ENV).to receive(:fetch).with('ALERT_WEBHOOK_SECRET', nil).and_return('')
        request.headers['X-Alert-Secret'] = ''
        ingest_as_signed_in_user
        expect(response).to have_http_status(:unauthorized)
        expect(Incident.count).to eq(0)
      end
    end

    it 'rejects a wrong secret' do
      request.headers['X-Alert-Secret'] = 'wrong'
      ingest_as_signed_in_user
      expect(response).to have_http_status(:unauthorized)
      expect(Incident.count).to eq(0)
    end

    it 'rejects a user JWT in place of the secret' do
      request.headers['X-Alert-Secret'] = nil
      request.headers['Authorization'] = auth_headers(role: 'user')['Authorization']
      ingest_as_signed_in_user
      expect(response).to have_http_status(:unauthorized)
      expect(Incident.count).to eq(0)
    end

    it 'accepts the secret as a Bearer token (Grafana contact point)' do
      request.headers['X-Alert-Secret'] = nil
      request.headers['Authorization'] = "Bearer #{alert_secret}"
      post :ingest, params: { alerts: [firing_alert] }
      expect(response).to have_http_status(:ok)
      expect(Incident.count).to eq(1)
    end
  end

  describe 'concurrent dedup=false alerts' do
    # Threads need their own committed connections, so no wrapping transaction.
    self.use_transactional_tests = false

    def on_own_connection(&block)
      Thread.new { ActiveRecord::Base.connection_pool.with_connection(&block) }
    end

    after { on_own_connection { Incident.where(affected_service: 'file-service').delete_all }.join }

    it 'still caps incidents at ALERT_DEDUP_BYPASS_LIMIT' do
      allow(ENV).to receive(:fetch).with('ALERT_DEDUP_BYPASS_LIMIT', '5').and_return('2')
      payload = ActionController::Parameters.new(firing_alert(labels: { dedup: 'false' })).permit!
      gate = Queue.new

      threads = Array.new(6) { on_own_connection { gate.pop && described_class.new.send(:process_alert, payload) } }
      6.times { gate << true }
      threads.each(&:join)

      expect(on_own_connection { Incident.where(affected_service: 'file-service').count }.value).to eq(2)
    end
  end
end
