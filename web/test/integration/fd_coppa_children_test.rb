require "test_helper"

class FdCoppaChildrenTest < ActionDispatch::IntegrationTest
  setup do
    Current.categories = nil
    @me = grant_role!("UME", "community_manager")
    @kase = make_case
  end

  def log(**params)
    post fd_case_actions_path(@kase), params: {
      type_key: "perma_ban", target_user_ids: ["UFAKEKID"], category_key: "under_13",
      reason: "said they are in fifth grade"
    }.merge(params)
  end

  test "under 13 category is offered" do
    assert Fd::InfractionCategory.active_key?("under_13")
    assert_equal "Under 13", Fd::InfractionCategory.label("under_13")
  end

  test "an under 13 deactivation queues one coppabot child" do
    sign_in_as(@me)
    log

    child = Fd::CoppaChild.where(case_id: @kase.id).sole
    guard = @kase.actions.sole.guard
    assert_equal "UFAKEKID", child.subject_id
    assert_equal guard.id, child.guard_id
    assert_equal "UME", child.queued_by
    assert_nil child.deactivated_at
    assert_equal "queued", child.stage
  end

  test "an under 13 action that does not deactivate queues nothing" do
    sign_in_as(@me)
    log(type_key: "warning")

    assert_equal 0, Fd::CoppaChild.count
  end

  test "a deactivation in another category queues nothing" do
    sign_in_as(@me)
    log(category_key: "spam")

    assert_equal 0, Fd::CoppaChild.count
  end

  test "editing a deactivation into under 13 queues it once" do
    sign_in_as(@me)
    log(category_key: "spam")
    action = @kase.actions.sole

    2.times do
      patch fd_case_action_path(@kase, action), params: { category_key: "under_13", reason: "said so in a thread" }
      action.reload
      patch fd_case_action_path(@kase, action), params: { category_key: "spam", reason: "said so in a thread" }
    end
    patch fd_case_action_path(@kase, action), params: { category_key: "under_13", reason: "said so in a thread" }

    assert_equal 1, Fd::CoppaChild.where(case_id: @kase.id).count
  end

  test "the actions tab shows the coppabot card and its admin link" do
    sign_in_as(@me)
    log
    Fd::CoppaChild.where(case_id: @kase.id).update_all(
      coppabot_id: "99", coppabot_status: "pending_consent",
      admin_url: "https://coppabot.example.test/admin/children/99", created_in_coppabot_at: Time.current
    )

    get fd_case_path(@kase, tab: "actions")

    assert_select ".coppa-child-list .state", text: "In COPPABot"
    assert_select ".coppa-child-list .state", text: "pending consent"
    assert_select "a[href=?]", "https://coppabot.example.test/admin/children/99"
  end

  test "the card shows a cancellation coppabot did not accept" do
    sign_in_as(@me)
    log
    Fd::CoppaChild.where(case_id: @kase.id).update_all(
      coppabot_id: "99", scheduled_sent_at: Time.current,
      schedule_cancel_error: "COPPABot kept the schedule; it may not support cancelling yet"
    )

    get fd_case_path(@kase, tab: "actions")

    assert_select ".coppa-child-list .lcite", text: /Cancelled deactivation not reported/
  end

  test "retry clears a given up child" do
    sign_in_as(@me)
    log
    child = Fd::CoppaChild.where(case_id: @kase.id).sole
    child.update_columns(gave_up_at: Time.current, attempts: 10, last_error: "validation_failed: email")

    get fd_case_path(@kase, tab: "actions")
    assert_select ".coppa-child-list .state", text: "COPPABot failed"

    post retry_fd_case_coppa_child_path(@kase, child)

    child.reload
    assert_nil child.gave_up_at
    assert_equal 0, child.attempts
    assert_redirected_to fd_case_path(@kase, tab: "actions")
  end
end
