require "test_helper"

class FdManualLinksTest < ActionDispatch::IntegrationTest
  include SeedsPipelineTables

  FIRST = "UMLFIRST".freeze
  SECOND = "UMLSECOND".freeze
  THIRD = "UMLTHIRD".freeze

  setup do
    @me = grant_role!("UMLBOSS", "firefighter")
    sign_in_as(@me)
    [FIRST, SECOND, THIRD].each { |user_id| member!(user_id) }
    seeded!("fd.member_link", "a_user_id", [FIRST, SECOND].min)
    seeded!("fd.member_link_verdict", "a_user_id", [FIRST, SECOND].min)
  end

  def post_link(b: SECOND, note: nil, back: fd_member_path(FIRST, tab: "links"))
    post fd_manual_links_path, params: { a: FIRST, b: b, note: note, back: back }
  end

  test "create records a ManualLink with the actor and writes an added audit entry" do
    assert_difference -> { Fd::ManualLink.count }, 1 do
      post_link(note: "same avatar")
    end
    assert_redirected_to fd_member_path(FIRST, tab: "links")
    assert_equal "Link added", flash[:notice]

    row = Fd::ManualLink.last
    assert_equal [[FIRST, SECOND].min, [FIRST, SECOND].max, "UMLBOSS", "same avatar"],
      [row.a_user_id, row.b_user_id, row.added_by, row.note]

    entry = Fd::AuditEntry.where(entity_type: "member_link_manual").order(:id).last
    assert_equal "added", entry.verb
    assert_equal "UMLBOSS", entry.actor_user_id
    assert_equal "same avatar", entry.after["note"]
    assert_nil entry.before
  end

  test "create rejects the same account, an unknown account, a repeat and a detected pair" do
    post_link(b: FIRST)
    assert_equal "Select two accounts", flash[:alert]

    post_link(b: "UMLNOBODY")
    assert_equal "Unknown account", flash[:alert]

    post_link
    assert_no_difference -> { Fd::ManualLink.count } do
      post_link
    end
    assert_equal "Link exists", flash[:alert]

    as_pipeline("INSERT INTO fd.member_link (a_user_id, b_user_id, score, top_signal) VALUES (?, ?, 9.0, 'ip_stable')",
      *[FIRST, THIRD].sort)
    seeded!("fd.member_link", "a_user_id", [FIRST, THIRD].min)
    assert_no_difference -> { Fd::ManualLink.count } do
      post_link(b: THIRD)
    end
    assert_equal "Link exists", flash[:alert]
  end

  test "create rejects a note over the limit and ignores an external back url" do
    assert_no_difference -> { Fd::ManualLink.count } do
      post_link(note: "x" * (Fd::ManualLink::NOTE_LIMIT + 1))
    end
    assert_equal "Note too long", flash[:alert]

    post_link(back: "https://elsewhere.example/steal")
    assert_redirected_to fd_links_path(view: "manual")
  end

  test "destroy removes the ManualLink and writes a removed audit entry" do
    post_link(note: "dm")
    link = Fd::ManualLink.last

    assert_difference -> { Fd::ManualLink.count }, -1 do
      delete fd_manual_link_path(link), params: { back: fd_links_path(view: "manual") }
    end
    assert_redirected_to fd_links_path(view: "manual")
    assert_equal "Link removed", flash[:notice]

    entry = Fd::AuditEntry.where(entity_type: "member_link_manual").order(:id).last
    assert_equal "removed", entry.verb
    assert_equal "dm", entry.before["note"]
    assert_nil entry.after
  end

  test "member links pane renders the add form, manual rows and a Remove button" do
    get fd_member_links_path(FIRST)
    assert_select "form.link-add input[name=a][value=?]", FIRST
    assert_select "form.link-add input[name=note]"
    assert_select "form.link-add input[type=submit][value=?]", "Add link"
    assert_select ".empty .empty-title", "No linked accounts"

    post_link(note: "same avatar")
    get fd_member_links_path(FIRST)
    assert_select ".data-table .state", "Manual"
    assert_select ".data-table .link-why", /same avatar/
    assert_select ".data-table button", "Remove"
    assert_select ".data-table a.btn", "Review"
    assert_select ".empty", 0

    get fd_member_links_path(SECOND)
    assert_select ".data-table .state", "Manual"
  end

  test "manual list shows manual pairs until a verdict is recorded and reviewed shows them after" do
    post_link(note: "same avatar")

    get fd_links_path(view: "manual")
    assert_select ".link-table .state", "Manual"
    assert_select ".link-table .link-why", /same avatar/
    assert_select "a.view[aria-current=true] .view-count", "1"

    get fd_links_path
    assert_select ".link-table .state", text: "Manual", count: 0

    post fd_link_verdicts_path, params: { a: FIRST, b: SECOND, verdict: "same_person" }
    get fd_links_path(view: "manual")
    assert_select ".link-table .state", text: "Manual", count: 0
    get fd_links_path(view: "reviewed")
    assert_select ".link-table .state", "Manual"
  end

  test "manual pair is not a cluster edge" do
    post_link
    assert_nil Fd::MemberLink.cluster_of(FIRST)
  end

  test "link compare renders the manual state and a Remove link button" do
    post_link(note: "same avatar")
    get fd_link_compare_path(a: FIRST, b: SECOND)
    assert_select ".cmp-score .state", "Manual"
    assert_select ".cmp-score .cmp-families", /same avatar/
    assert_select ".cmp-score button", "Remove link"
  end

  test "without case.open the form is hidden and create and destroy are refused" do
    post_link
    link = Fd::ManualLink.last
    override_capability!("firefighter", "case.open", false, by: "UMLBOSS")

    get fd_member_links_path(FIRST)
    assert_select "form.link-add", 0
    assert_select ".data-table button", text: "Remove", count: 0

    assert_no_difference -> { Fd::ManualLink.count } do
      post_link(b: THIRD)
      delete fd_manual_link_path(link)
    end
  end
end
