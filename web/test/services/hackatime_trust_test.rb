require "test_helper"

class HackatimeTrustTest < ActiveSupport::TestCase
  def with_response(status, body, &block)
    calls = []
    original_get = ExternalLookup.method(:get)
    ExternalLookup.define_singleton_method(:get) do |uri|
      calls << uri
      raise body if body.is_a?(Class)

      ExternalLookup::Response.new(status: status, body: body)
    end
    block.call(calls)
  ensure
    ExternalLookup.define_singleton_method(:get, original_get)
  end

  test "hackatime_trust_for_status_200_returns_level" do
    with_response(200, { "trust_level" => "green", "trust_value" => 2 }) do |calls|
      result = HackatimeTrust.for("U0A5PLKMB25")

      assert_equal "green", result.level
      assert_equal "Green", result.label
      assert_predicate result, :found?
      assert_equal "https://hackatime.hackclub.com/api/v1/users/U0A5PLKMB25/trust_factor", calls.first.to_s
    end
  end

  test "hackatime_trust_for_status_404_returns_not_found" do
    with_response(404, { "error" => "User not found" }) do
      result = HackatimeTrust.for("UNOACCOUNT1")

      assert_not_predicate result, :found?
      assert_equal "Not found", result.label
    end
  end

  test "hackatime_trust_for_status_500_returns_nil" do
    with_response(500, nil) do
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
    end
  end

  test "hackatime_trust_for_unexpected_body_returns_nil" do
    with_response(200, { "trust_value" => 2 }) do
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
    end
  end

  test "hackatime_trust_for_network_error_returns_nil" do
    with_response(nil, Net::ReadTimeout) do
      assert_nil HackatimeTrust.for("U0A5PLKMB25")
    end
  end

  test "hackatime_trust_for_non_member_id_skips_request" do
    with_response(200, { "trust_level" => "green" }) do |calls|
      assert_nil HackatimeTrust.for("42")
      assert_nil HackatimeTrust.for("")
      assert_nil HackatimeTrust.for(nil)
      assert_empty calls
    end
  end

  test "hackatime_trust_for_repeat_lookup_uses_cache" do
    with_memory_store do
      with_response(200, { "trust_level" => "blue" }) do |calls|
        2.times { assert_equal "blue", HackatimeTrust.for("U0A5PLKMB25").level }

        assert_equal 1, calls.size
      end
    end
  end

  test "hackatime_trust_for_failure_is_not_cached" do
    with_memory_store do
      with_response(500, nil) { HackatimeTrust.for("U0A5PLKMB25") }
      with_response(200, { "trust_level" => "red" }) do |calls|
        assert_equal "red", HackatimeTrust.for("U0A5PLKMB25").level
        assert_equal 1, calls.size
      end
    end
  end
end
