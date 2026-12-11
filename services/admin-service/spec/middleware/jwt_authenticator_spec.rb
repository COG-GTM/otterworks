require 'rails_helper'

RSpec.describe JwtAuthenticator do
  let(:secret) { Rails.application.secrets.jwt_secret }
  let(:app) { ->(env) { [200, {}, [env['jwt.user_email'].to_s]] } }
  let(:payload) { { sub: SecureRandom.uuid, email: 'admin@otterworks.com', role: 'super_admin', aud: 'otterworks' } }

  def call(token)
    env = Rack::MockRequest.env_for('/api/v1/admin/incidents',
                                    'HTTP_AUTHORIZATION' => "Bearer #{token}")
    described_class.new(app).call(env)
  end

  %w[HS256 HS384 HS512].each do |algorithm|
    it "accepts a token signed with #{algorithm}" do
      status, _headers, body = call(JWT.encode(payload, secret, algorithm))
      expect(status).to eq(200)
      expect(body.first).to eq('admin@otterworks.com')
    end
  end

  it "normalizes auth-service's uppercase `roles` array to one lowercase role" do
    role_app = ->(env) { [200, {}, [env['jwt.user_role'].to_s]] }
    env = Rack::MockRequest.env_for(
      '/api/v1/admin/incidents',
      'HTTP_AUTHORIZATION' =>
        "Bearer #{JWT.encode({ sub: SecureRandom.uuid, roles: %w[USER ADMIN], aud: 'otterworks' }, secret, 'HS512')}"
    )
    _status, _headers, body = described_class.new(role_app).call(env)
    expect(body.first).to eq('admin')
  end

  it 'rejects a token signed with the wrong secret' do
    status, _headers, body = call(JWT.encode(payload, 'not-the-secret', 'HS512'))
    expect(status).to eq(401)
    expect(JSON.parse(body.first)['error']).to eq('Invalid or expired token')
  end

  context 'when tokens are bound to a tenant' do
    around do |example|
      previous = ENV.fetch('JWT_AUDIENCE', nil)
      ENV['JWT_AUDIENCE'] = 'otterworks-main'
      example.run
    ensure
      ENV['JWT_AUDIENCE'] = previous
    end

    let(:owner_claims) { { sub: SecureRandom.uuid, email: 'attacker@otterworks.com', roles: %w[OWNER] } }

    it "accepts a token issued for this tenant" do
      status, = call(JWT.encode(owner_claims.merge(aud: 'otterworks-main'), secret, 'HS512'))
      expect(status).to eq(200)
    end

    it 'rejects an OWNER token issued for another tenant, even with a valid signature' do
      status, _headers, body = call(JWT.encode(owner_claims.merge(aud: 'otterworks-attacker'), secret, 'HS512'))
      expect(status).to eq(401)
      expect(JSON.parse(body.first)['error']).to eq('Invalid or expired token')
    end

    it 'rejects a token that names no tenant' do
      status, = call(JWT.encode(owner_claims, secret, 'HS512'))
      expect(status).to eq(401)
    end
  end
end
