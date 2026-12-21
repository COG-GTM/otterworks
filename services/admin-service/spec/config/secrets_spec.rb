require 'rails_helper'

RSpec.describe 'config/secrets.yml' do
  around do |example|
    original = ENV.fetch('JWT_SECRET', nil)
    example.run
  ensure
    ENV['JWT_SECRET'] = original
  end

  def production_jwt_secret
    Rails.application.config_for(:secrets, env: 'production')[:jwt_secret]
  end

  it 'loads a production JWT_SECRET containing YAML special characters verbatim' do
    ENV['JWT_SECRET'] = %(@weird: #secret "quoted" 'single')
    expect(production_jwt_secret).to eq(%(@weird: #secret "quoted" 'single'))
  end

  it 'leaves the production secret nil when JWT_SECRET is unset' do
    ENV.delete('JWT_SECRET')
    expect(production_jwt_secret).to be_nil
  end
end
