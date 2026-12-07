require 'rails_helper'

RSpec.describe Api::V1::Admin::AlertsController do
  before do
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

    it 'stops honoring dedup=false once a service hits the bypass limit' do
      (described_class::DEDUP_BYPASS_LIMIT + 2).times do
        post :ingest, params: { alerts: [firing_alert(labels: { dedup: 'false' })] }
      end
      expect(Incident.count).to eq(described_class::DEDUP_BYPASS_LIMIT)
      expect(DevinSessionService).to have_received(:create_session)
        .exactly(described_class::DEDUP_BYPASS_LIMIT).times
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
    let(:secret) { 'test-alert-secret' }

    def stub_alert_secret(value)
      allow(ENV).to receive(:fetch).and_call_original
      allow(ENV).to receive(:fetch).with('ALERT_WEBHOOK_SECRET', nil).and_return(value)
    end

    before { stub_alert_secret(secret) }

    it "rejects a normal user's token without the secret and creates no incident" do
      request.headers.merge!(auth_headers(email: 'user@example.com', role: 'user'))

      post :ingest, params: { alerts: [firing_alert] }

      expect(response).to have_http_status(:unauthorized)
      expect(Incident.count).to eq(0)
      expect(DevinSessionService).not_to have_received(:create_session)
    end

    it 'rejects a wrong X-Alert-Secret' do
      request.headers['X-Alert-Secret'] = 'wrong'

      post :ingest, params: { alerts: [firing_alert] }

      expect(response).to have_http_status(:unauthorized)
      expect(Incident.count).to eq(0)
    end

    it 'accepts the secret as X-Alert-Secret' do
      request.headers['X-Alert-Secret'] = secret

      post :ingest, params: { alerts: [firing_alert] }

      expect(response).to have_http_status(:ok)
      expect(Incident.count).to eq(1)
    end

    it 'accepts the secret as a Bearer token (Grafana contact point)' do
      request.headers['Authorization'] = "Bearer #{secret}"

      post :ingest, params: { alerts: [firing_alert] }

      expect(response).to have_http_status(:ok)
      expect(Incident.count).to eq(1)
    end

    it 'rejects every request when the secret is set but blank' do
      stub_alert_secret('  ')

      post :ingest, params: { alerts: [firing_alert] }

      expect(response).to have_http_status(:unauthorized)
      expect(Incident.count).to eq(0)
    end

    it 'fails closed outside development/test when the secret is unset' do
      stub_alert_secret(nil)
      allow(Rails).to receive(:env).and_return(ActiveSupport::StringInquirer.new('production'))
      request.headers.merge!(auth_headers(email: 'user@example.com', role: 'user'))

      post :ingest, params: { alerts: [firing_alert] }

      expect(response).to have_http_status(:unauthorized)
      expect(Incident.count).to eq(0)
      expect(DevinSessionService).not_to have_received(:create_session)
    end
  end
end
