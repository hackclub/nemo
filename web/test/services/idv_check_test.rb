require "test_helper"

class IdvCheckTest < ActiveSupport::TestCase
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

  test "idv_check_for_verified_eligible_returns_status" do
    with_response(200, { "result" => "verified_eligible", "note" => "public" }) do |calls|
      result = IdvCheck.for("U0A5PLKMB25")

      assert_equal "verified_eligible", result.status
      assert_equal "Verified", result.label
      assert_predicate result, :found?
      assert_equal "https://identity.hackclub.com/api/external/check?slack_id=U0A5PLKMB25", calls.first.to_s
    end
  end

  test "idv_check_for_not_found_returns_not_found" do
    with_response(200, { "result" => "not_found" }) do
      result = IdvCheck.for("UNORECORD1")

      assert_not_predicate result, :found?
      assert_equal "Not found", result.label
    end
  end

  test "idv_check_for_unlisted_result_returns_humanized_label" do
    with_response(200, { "result" => "needs_submission" }) do
      result = IdvCheck.for("U0A5PLKMB25")

      assert_predicate result, :found?
      assert_equal "Needs submission", result.label
    end
  end

  test "idv_check_for_status_400_returns_nil" do
    with_response(400, nil) do
      assert_nil IdvCheck.for("U0A5PLKMB25")
    end
  end

  test "idv_check_for_missing_result_returns_nil" do
    with_response(200, { "note" => "public" }) do
      assert_nil IdvCheck.for("U0A5PLKMB25")
    end
  end

  test "idv_check_for_network_error_returns_nil" do
    with_response(nil, Net::OpenTimeout) do
      assert_nil IdvCheck.for("U0A5PLKMB25")
    end
  end

  test "idv_check_for_non_member_id_skips_request" do
    with_response(200, { "result" => "verified_eligible" }) do |calls|
      assert_nil IdvCheck.for("user@example.com")
      assert_empty calls
    end
  end
end
