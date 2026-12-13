class IdvCheck < ExternalLookup
  BASE_URL = "https://identity.hackclub.com".freeze
  NOT_FOUND = "not_found".freeze
  LABELS = { "verified_eligible" => "Verified" }.freeze

  Result = Struct.new(:status, keyword_init: true) do
    def found? = status != NOT_FOUND

    def label = LABELS.fetch(status) { status.humanize }
  end

  def self.uri_for(user_id)
    URI.join("#{BASE_URL}/", "api/external/check").tap do |uri|
      uri.query = URI.encode_www_form(slack_id: user_id)
    end
  end

  def self.build(response)
    return nil unless response.status == 200 && response.body.is_a?(Hash)

    status = response.body["result"].presence
    Result.new(status: status.to_s) if status
  end
end
