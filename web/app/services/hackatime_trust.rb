class HackatimeTrust < ExternalLookup
  BASE_URL = "https://hackatime.hackclub.com".freeze

  Result = Struct.new(:level, keyword_init: true) do
    def found? = level.present?

    def label = found? ? level.capitalize : "Not found"
  end

  def self.uri_for(user_id)
    URI.join("#{BASE_URL}/", "api/v1/users/#{CGI.escape(user_id)}/trust_factor")
  end

  def self.build(response)
    case response.status
    when 200
      level = response.body["trust_level"].presence if response.body.is_a?(Hash)
      Result.new(level: level.to_s) if level
    when 404
      Result.new(level: nil)
    end
  end
end
