require "net/http"

class ExternalLookup
  MEMBER_ID = /\A[UW][A-Z0-9]{2,}\z/
  CACHE_TTL = 10.minutes
  OPEN_TIMEOUT = 2
  READ_TIMEOUT = 5

  Response = Struct.new(:status, :body, keyword_init: true)

  def self.for(user_id)
    return nil unless user_id.to_s.match?(MEMBER_ID)

    Rails.cache.fetch([name.underscore, user_id], expires_in: CACHE_TTL, skip_nil: true) do
      lookup(user_id)
    end
  end

  def self.lookup(user_id)
    fetch(user_id)
  rescue StandardError => e
    Rails.logger.warn("#{name.underscore}: #{e.class} for #{user_id}")
    nil
  end

  def self.fetch(user_id)
    build(get(uri_for(user_id)))
  end

  def self.get(uri, headers = {})
    request = Net::HTTP::Get.new(uri)
    headers.each { |name, value| request[name] = value }
    response = Net::HTTP.start(uri.host, uri.port, use_ssl: uri.scheme == "https",
      open_timeout: OPEN_TIMEOUT, read_timeout: READ_TIMEOUT) do |http|
      http.request(request)
    end
    Response.new(status: response.code.to_i, body: parse(response.body))
  end

  def self.parse(body)
    JSON.parse(body.to_s)
  rescue JSON::ParserError
    nil
  end
end
