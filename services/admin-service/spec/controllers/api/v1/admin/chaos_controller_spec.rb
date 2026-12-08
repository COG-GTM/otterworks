require 'rails_helper'

RSpec.describe Api::V1::Admin::ChaosController do
  let(:redis) { instance_double(Redis, setex: 'OK', keys: [], del: 0) }

  before do
    allow(ENV).to receive(:fetch).and_call_original
    allow(ENV).to receive(:fetch).with('CHAOS_SECRET', nil).and_return(nil)
    allow(Redis).to receive(:new).and_return(redis)
    allow(ChaosProbeService).to receive(:start)
  end

  let(:scenario) { { service: 'search-service', scenario: 'suggest_500' } }

  context 'when CHAOS_SECRET is not configured' do
    it 'rejects a non-admin user and sets no chaos flag' do
      set_jwt_env(request, role: 'user')
      post :trigger, params: scenario
      expect(response).to have_http_status(:forbidden)
      expect(redis).not_to have_received(:setex)
    end

    it 'rejects a request with no identity' do
      post :trigger, params: scenario
      expect(response).to have_http_status(:forbidden)
      expect(redis).not_to have_received(:setex)
    end

    it 'rejects a non-admin user resetting chaos' do
      set_jwt_env(request, role: 'user')
      delete :reset
      expect(response).to have_http_status(:forbidden)
      expect(redis).not_to have_received(:keys)
    end

    it 'lets an admin trigger a scenario' do
      set_jwt_env(request, role: 'admin')
      post :trigger, params: scenario
      expect(response).to have_http_status(:ok)
      expect(redis).to have_received(:setex).with('chaos:search-service:suggest_500', 600, '1')
    end
  end

  context 'when CHAOS_SECRET is configured' do
    before { allow(ENV).to receive(:fetch).with('CHAOS_SECRET', nil).and_return('chaos-secret') }

    it 'still requires the secret from an admin' do
      set_jwt_env(request, role: 'admin')
      post :trigger, params: scenario
      expect(response).to have_http_status(:unauthorized)
    end

    it 'accepts an admin with the secret' do
      set_jwt_env(request, role: 'admin')
      request.headers['X-Chaos-Secret'] = 'chaos-secret'
      post :trigger, params: scenario
      expect(response).to have_http_status(:ok)
    end
  end
end
