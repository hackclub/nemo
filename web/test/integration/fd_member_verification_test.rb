require "test_helper"

class FdMemberVerificationTest < ActionDispatch::IntegrationTest
  teardown do
    OmniAuth.config.test_mode = false
    OmniAuth.config.mock_auth[:hackclub] = nil
  end

  def stub_lookup(klass, result)
    original_for = klass.method(:for)
    klass.define_singleton_method(:for) { |_user_id| result }
    yield
  ensure
    klass.define_singleton_method(:for, original_for)
  end

  def hackatime(level) = HackatimeTrust::Result.new(level: level)

  def idv(status) = IdvCheck::Result.new(status: status)

  test "hackatime_frame_signed_out_redirects_to_login" do
    get fd_member_hackatime_path("UTESTSUBJ1")

    assert_redirected_to login_path
  end

  test "idv_frame_signed_out_redirects_to_login" do
    get fd_member_idv_path("UTESTSUBJ1")

    assert_redirected_to login_path
  end

  test "hackatime_frame_without_case_read_is_refused" do
    sign_in_as(Account.find_or_create_by!(user_id: "UTESTNONE1"))

    get fd_member_hackatime_path("UTESTSUBJ1")

    assert_redirected_to root_path
  end

  test "idv_frame_without_case_read_is_refused" do
    sign_in_as(Account.find_or_create_by!(user_id: "UTESTNONE1"))

    get fd_member_idv_path("UTESTSUBJ1")

    assert_redirected_to root_path
  end

  test "hackatime_frame_renders_level_with_tone" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(HackatimeTrust, hackatime("green")) { get fd_member_hackatime_path("UTESTSUBJ1") }

    assert_response :success
    assert_includes response.body, "Hackatime trust"
    assert_includes response.body, "<span class=\"state-good\">Green</span>"
    assert_includes response.body, "id=\"member-hackatime\""
    assert_not_includes response.body, "<html"
  end

  test "hackatime_frame_blue_level_renders_info_tone" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(HackatimeTrust, hackatime("blue")) { get fd_member_hackatime_path("UTESTSUBJ1") }

    assert_includes response.body, "<span class=\"state-info\">Blue</span>"
    assert_not_includes response.body, "is-none"
  end

  test "hackatime_frame_yellow_level_renders_warning_tone" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(HackatimeTrust, hackatime("yellow")) { get fd_member_hackatime_path("UTESTSUBJ1") }

    assert_includes response.body, "<span class=\"state-warn\">Yellow</span>"
  end

  test "hackatime_frame_red_level_renders_critical_tone" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(HackatimeTrust, hackatime("red")) { get fd_member_hackatime_path("UTESTSUBJ1") }

    assert_includes response.body, "<span class=\"state-crit\">Red</span>"
  end

  test "hackatime_frame_without_account_renders_not_found" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(HackatimeTrust, hackatime(nil)) { get fd_member_hackatime_path("UTESTSUBJ1") }

    assert_includes response.body, "Not found"
    assert_includes response.body, "is-none"
  end

  test "hackatime_frame_on_lookup_failure_renders_unavailable" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(HackatimeTrust, nil) { get fd_member_hackatime_path("UTESTSUBJ1") }

    assert_response :success
    assert_includes response.body, "n/a"
    assert_includes response.body, "is-none"
  end

  test "idv_frame_renders_verified_status_with_tone" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(IdvCheck, idv("verified_eligible")) { get fd_member_idv_path("UTESTSUBJ1") }

    assert_response :success
    assert_includes response.body, "id=\"member-idv\""
    assert_includes response.body, "<span class=\"state-good\">Verified</span>"
  end

  test "idv_frame_without_record_renders_not_found" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(IdvCheck, idv("not_found")) { get fd_member_idv_path("UTESTSUBJ1") }

    assert_includes response.body, "Not found"
    assert_includes response.body, "is-none"
  end

  test "idv_frame_on_lookup_failure_renders_unavailable" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))

    stub_lookup(IdvCheck, nil) { get fd_member_idv_path("UTESTSUBJ1") }

    assert_includes response.body, "n/a"
  end

  test "member_page_embeds_frames_without_calling_external_apis" do
    sign_in_as(grant_role!("UTESTCM1", "community_manager"))
    calls = []
    original_get = ExternalLookup.method(:get)
    ExternalLookup.define_singleton_method(:get) { |uri| calls << uri }

    get fd_member_path("UTESTSUBJ1")

    assert_response :success
    assert_empty calls
    assert_select "turbo-frame#member-hackatime[src=?]", fd_member_hackatime_path("UTESTSUBJ1")
    assert_select "turbo-frame#member-idv[src=?]", fd_member_idv_path("UTESTSUBJ1")
  ensure
    ExternalLookup.define_singleton_method(:get, original_get)
  end
end
