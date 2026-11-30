module Fd
  class MemberRecord
    Mark = Struct.new(:case_id, :at, :tone, :label, keyword_init: true)

    TONES = {
      "open" => "open",
      "done" => "action taken",
      "clear" => "resolved, no action",
      "in" => "not the subject"
    }.freeze

    def initialize(user_id)
      @user_id = user_id
    end

    attr_reader :user_id

    def subject_cases
      @subject_cases ||= Case.with_subject(user_id)
        .includes(:subjects, :assignees).oldest_first.to_a
    end

    def logged_cases
      @logged_cases ||= Case.where(id: logged_case_ids)
        .includes(:participants, :assignees).oldest_first.to_a
    end

    def referenced_user_ids
      [user_id] +
        subject_cases.flat_map { |kase| kase.subject_user_ids + kase.assignee_user_ids } +
        logged_cases.flat_map(&:assignee_user_ids) +
        actions.flat_map { |action| [action.decided_by, action.performed_by, action.reversed_by] } +
        guards_on_no_case.flat_map(&:referenced_user_ids) +
        photo_removals.flat_map(&:referenced_user_ids) +
        notes.map(&:author) +
        notes.flat_map { |note| Mentions.ids(note.body) }
    end

    def actions
      @actions ||= Action.for_target(user_id).to_a
    end

    def guards
      @guards ||= MemberGuard.active.for_subject(user_id).oldest_first.to_a
    end

    def scheduled_guards
      @scheduled_guards ||= MemberGuard.scheduled.for_subject(user_id).oldest_first.to_a
    end

    def guards_on_no_case
      @guards_on_no_case ||= MemberGuard.for_subject(user_id).listed.on_no_case.oldest_first.to_a
    end

    def photo_removals
      @photo_removals ||= PhotoRemoval.for_member(user_id).finished.newest_first.to_a
    end

    def photo_removal_evidence_ids
      @photo_removal_evidence_ids ||= PhotoRemovalEvidence
        .where(removal_id: photo_removals.map(&:id)).pluck(:removal_id).to_set
    end

    def notes
      @notes ||= Note.for_subject(user_id).visible.recent_first.to_a
    end

    def open_case
      subject_cases.find { |kase| !kase.resolved? }
    end

    def priors
      @priors ||= Case.prior_count(user_id, within: Case::PRIOR_WINDOW)
    end

    def action_groups
      @action_groups ||= actions.group_by { |action| action.group_id || action.id }.values
        .map { |members| members.sort_by(&:id) }
    end

    def reversed_actions
      action_groups.count { |members| members.all?(&:reversed?) }
    end

    def action_count
      action_groups.size + guards_on_no_case.size + photo_removals.size
    end

    def anything?
      subject_cases.any? || logged_cases.any?
    end

    def cases_named
      cases_by_date.size
    end

    def first_case_at
      cases_by_date.first&.opened_at
    end

    def last_case_at
      cases_by_date.last&.opened_at
    end

    def timeline
      span = seconds_covered
      cases_by_date.map do |kase|
        at = kase.opened_at
        Mark.new(
          case_id: kase.id,
          at: at,
          tone: tone_for(kase),
          label: span.zero? ? 50 : (((at - first_case_at) / span) * 100).round(1)
        )
      end
    end

    def quiet_months
      return nil if cases_by_date.size < 2

      gaps = cases_by_date.each_cons(2).map { |before, after| after.opened_at - before.opened_at }
      months = (gaps.max / 30.days).floor
      months >= 3 ? months : nil
    end

    private

    def cases_by_date
      @cases_by_date ||= (subject_cases + logged_cases).uniq(&:id).sort_by(&:opened_at)
    end

    def seconds_covered
      return 0 if cases_by_date.size < 2

      cases_by_date.last.opened_at - cases_by_date.first.opened_at
    end

    def logged_case_ids
      @logged_case_ids ||= CaseParticipant.where(user_id: user_id)
        .where.not(role: "subject").distinct.pluck(:case_id)
    end

    def tone_for(kase)
      return "in" unless subject_cases.include?(kase)
      return "open" unless kase.resolved?

      actioned_cases.include?(kase.id) ? "done" : "clear"
    end

    def actioned_cases
      @actioned_cases ||= Action.where(case_id: cases_by_date.map(&:id)).distinct.pluck(:case_id).to_set
    end
  end
end
