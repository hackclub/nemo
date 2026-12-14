require "test_helper"

class HackatimeTrustTest < ActiveSupport::TestCase
  API_KEY = "test-admin-key".freeze

  def with_api_key(value)
    was = ENV["HACKATIME_ADMIN_API_KEY"]
    ENV["HACKATIME_ADMIN_API_KEY"] = value
    yield
  ensure
    ENV["HACKATIME_ADMIN_API_KEY"] = was
  end

  def account(user_id = 42) = [200, { "user_id" => user_id, "slack_uid" => "U0A5PLKMB25" }]

  def info(level) = [200, { "user" => { "id" => 42, "trust_level" => level } }]

  def with_responses(account:, info: nil, &block)
    calls = []
    original_get = ExternalLookup.method(:get)
    ExternalLookup.define_singleton_method(:get) do |uri, headers = {}|
      calls << [uri.to_s, headers]
      status, body = uri.path.include?("lookup_slack_uid") ? account : info
      raise body if body.is_a?(Class)

      ExternalLookup::Response.new(status: status, body: body)
    end
    with_api_key(API_KEY) { block.call(calls) }
  ensure
    ExternalLookup.define_singleton_method(:get, original_get)
  end

  test "hackatime_trust_for_known_account_returns_level" do
    with_responses(account: account, info: info("green")) do |calls|
      result = HackatimeTrust.for("U0A5PLKMB25")

      assert_equal "green", result.level
      assert_equal "Green", result.label
      assert_predicate result, :found?
      assert_equal [
        "https://hackatime.hackclub.com/api/v1/users/lookup_slack_uid/U0A5PLKMB25",
        "https://hackatime.hackclub.com/api/admin/v1/user/info?id=42"
      ], calls.map(&:first)
    end
  end

  test "hackatime_trust_for_yellow_level_returns_level" do
    with_responses(account: account, info: info("yellow")) do
      assert_equal "yellow", HackatimeTrust.for("U0A5PLKMB25").level
    end
  end

  test "hackatime_trust_for_requests_send_bearer_key" do
    with_responses(account: account, info: info("blue")) do |calls|
      HackatimeTrust.for("U0A5PLKMB25")

      assert_equal [ "Bearer #{API_KEY}" ], calls.map { |_, headers| headers["Authorization"] }.uniq
      assert_equal 2, calls.size
    end
  end

  test "hackatime_trust_for_unknown_slack_id_returns_not_found" do
    with_responses(account: [404, { "error" => "User not found" }]) do |calls|
      result = HackatimeTrust.for("UNOACCOUNT1")

      assert_not_predicate result, :found?
      assert_equal "Not found", result.label
      assert_equal 1, calls.size
    end
  end

  test "hackatime_trust_for_unknown_hackatime_id_returns_not_found" do
    with_responses(account: account, info: [404, nil]) do
      assert_not_predicate HackatimeTrust.for("U0A5PLKMB25"), :found?
    end
  end

  test "hackatime_trust_for_account_lookup_failure_returns_nil" do
    with_responses(account: [500, nil]) do |calls|
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
      assert_equal 1, calls.size
    end
  end

  test "hackatime_trust_for_account_without_user_id_returns_nil" do
    with_responses(account: [200, { "slack_uid" => "U0A5PLKMB25" }]) do |calls|
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
      assert_equal 1, calls.size
    end
  end

  test "hackatime_trust_for_rejected_key_returns_nil" do
    with_responses(account: account, info: [403, { "error" => "forbidden" }]) do
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
    end
  end

  test "hackatime_trust_for_unexpected_body_returns_nil" do
    with_responses(account: account, info: [200, { "user" => { "id" => 42 } }]) do
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
    end
  end

  test "hackatime_trust_for_network_error_returns_nil" do
    with_responses(account: [nil, Net::ReadTimeout]) do
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
    end
  end

  test "hackatime_trust_for_non_member_id_skips_request" do
    with_responses(account: account, info: info("green")) do |calls|
      assert_nil HackatimeTrust.for("42")
      assert_nil HackatimeTrust.for("")
      assert_nil HackatimeTrust.for(nil)
      assert_empty calls
    end
  end

  test "hackatime_trust_for_missing_api_key_skips_request" do
    with_responses(account: account, info: info("green")) do |calls|
      with_api_key("") do
        assert_nil HackatimeTrust.for("U0A5PLKMB25")
        assert_empty calls
      end
    end
  end

  test "hackatime_trust_for_repeat_lookup_uses_cache" do
    with_memory_store do
      with_responses(account: account, info: info("blue")) do |calls|
        2.times { assert_equal "blue", HackatimeTrust.for("U0A5PLKMB25").level }

        assert_equal 2, calls.size
      end
    end
  end

  test "hackatime_trust_for_failure_is_not_cached" do
    with_memory_store do
      with_responses(account: [500, nil]) { HackatimeTrust.for("U0A5PLKMB25") }
      with_responses(account: account, info: info("red")) do |calls|
        assert_equal "red", HackatimeTrust.for("U0A5PLKMB25").level
        assert_equal 2, calls.size
      end
    end
  end
end
