require "test_helper"

class FdActionMultipleTargetsTest < ActionDispatch::IntegrationTest
  TARGETS = %w[UONE UTWO UTHREE].freeze

  setup do
    @me = grant_role!("UME", "community_manager")
    @kase = make_case
    sign_in_as(@me)
  end

  def log(**params)
    post fd_case_actions_path(@kase), params: {
      type_key: "warning", target_user_ids: TARGETS, reason: "kept at it after being asked to stop"
    }.merge(params)
  end

  def logged = @kase.actions.order(:id).to_a

  test "logs one action per target and attaches each as a subject" do
    log

    assert_equal TARGETS, logged.map(&:target_user_id)
    assert_equal TARGETS, (@kase.reload.subject_user_ids - ["USUB"]).sort_by { |user_id| TARGETS.index(user_id) }
    assert_equal "Warning logged on case #{@kase.id} against 3 members · 3 members added to case", flash[:notice]
    assert_equal 3, Fd::AuditEntry.where(entity_type: "action", verb: "performed", entity_id: logged.map(&:id)).count
  end

  test "each target gets its own group of additional actions" do
    log(also: %w[dm])

    assert_equal 6, logged.size
    assert_equal [2, 2, 2], logged.group_by(&:group_id).values.map(&:size)
    assert_equal TARGETS, logged.select { |action| action.type_key == "warning" }.map(&:target_user_id)
    assert_equal "Warning, DM logged on case #{@kase.id} against 3 members · 3 members added to case", flash[:notice]
  end

  test "one echo line names every target" do
    log

    echo = Fd::CaseChat.where(case_id: @kase.id).sole
    assert_match(/\AWarning logged on <@UONE>, <@UTWO>, <@UTHREE>: kept at it/, echo.body)
  end

  test "a target repeated in the form is logged once" do
    log(target_user_ids: %w[UONE UONE])

    assert_equal ["UONE"], logged.map(&:target_user_id)
  end

  test "one invalid target refuses the whole submission" do
    log(target_user_ids: %w[UONE nope])

    assert_equal 0, logged.size
    assert_match(/nope is not a member id/, flash[:alert])
    assert_not_includes @kase.reload.subject_user_ids, "UONE"
  end

  test "more than the target cap is refused" do
    log(target_user_ids: (1..Fd::LogsActions::MAX_TARGETS + 1).map { |n| "U#{n}XYZ" })

    assert_equal 0, logged.size
    assert_match(/Select at most #{Fd::LogsActions::MAX_TARGETS} targets/, flash[:alert])
  end

  test "an enforcing action opens a guard for every target" do
    log(type_key: "shush", duration: "2d")

    guards = Fd::MemberGuard.where(subject_id: TARGETS).order(:subject_id).to_a
    assert_equal TARGETS.sort, guards.map(&:subject_id)
    assert_equal logged.map(&:guard_id).sort, guards.map(&:id).sort
  end

  test "bans queue one deactivation per target" do
    log(type_key: "perma_ban")

    assert_equal 3, Fd::MemberGuard.where(subject_id: TARGETS, kind: Fd::MemberGuard::DEACTIVATION).count
    assert_match(/against 3 members · 3 deactivations queued/, flash[:notice])
  end

  test "a scheduled deactivation on one target refuses the whole submission" do
    Fd::MemberGuard.create!(kind: "deactivation", subject_id: "UTWO", opened_by: "UMOD", reason: "raid",
      state: "scheduled", starts_at: 3.days.from_now, expires_at: 10.days.from_now)

    log(type_key: "perma_ban", starts_on: 2.days.from_now.to_date.iso8601, starts_time: "14:00")

    assert_equal 0, logged.size
    assert_match(/UTWO already has a scheduled deactivation/, flash[:alert])
  end

  test "the standing guard is ignored when several targets are posted" do
    guard = Fd::MemberGuard.open!(kind: "shush", subject_id: "UONE", by: "UMOD", reason: "flooding",
      expires_at: 2.days.from_now)

    log(type_key: "shush", duration: "2d", standing_guard_id: guard.id)

    assert_equal TARGETS, logged.map(&:target_user_id)
    assert_equal 1, Fd::MemberGuard.where(subject_id: "UONE").count
  end
end
