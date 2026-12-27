class HackatimeTrust < ExternalLookup
  BASE_URL = "https://hackatime.hackclub.com".freeze

  Result = Struct.new(:level, keyword_init: true) do
    def found? = level.present?

    def label = found? ? level.capitalize : "Not found"
  end

  def self.account_uri(slack_id)
    URI.join("#{BASE_URL}/", "api/v1/users/lookup_slack_uid/#{CGI.escape(slack_id)}")
  end

  def self.info_uri(hackatime_id)
    URI.join("#{BASE_URL}/", "api/admin/v1/user/info").tap do |uri|
      uri.query = URI.encode_www_form(id: hackatime_id)
    end
  end

  def self.api_key = ENV["HACKATIME_ADMIN_API_KEY"].presence

  def self.fetch(slack_id)
    return nil unless api_key

    headers = { "Authorization" => "Bearer #{api_key}", "Accept" => "application/json" }
    account = get(account_uri(slack_id), headers)
    return build(account) unless account.status == 200

    hackatime_id = account.body["user_id"] if account.body.is_a?(Hash)
    build(get(info_uri(hackatime_id), headers)) if hackatime_id
  end

  def self.build(response)
    case response.status
    when 200
      user = response.body["user"] if response.body.is_a?(Hash)
      level = user["trust_level"].presence if user.is_a?(Hash)
      Result.new(level: level.to_s) if level
    when 404
      Result.new(level: nil)
    end
  end
end
