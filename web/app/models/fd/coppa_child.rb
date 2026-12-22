module Fd
  class CoppaChild < ApplicationRecord
    self.table_name = "fd.coppa_children"

    CATEGORY = "under_13".freeze
    GRACE = 48.hours

    belongs_to :kase, class_name: "Fd::Case", foreign_key: :case_id, inverse_of: false
    belongs_to :guard, class_name: "Fd::MemberGuard", foreign_key: :guard_id, optional: true,
      inverse_of: false

    scope :oldest_first, -> { order(:queued_at, :id) }

    def self.suggested_subjects(kase, children: for_cases(kase.family_ids))
      return [] if kase.resolved? || kase.category_key != CATEGORY

      subjects = kase.subject_user_ids - children.map(&:subject_id)
      return [] if subjects.empty?

      subjects - MemberGuard.active_or_scheduled
        .where(kind: MemberGuard::DEACTIVATION, subject_id: subjects).pluck(:subject_id)
    end

    def self.wanted_for?(action)
      action.category_key == CATEGORY && !action.reversed? && action.targets_member? &&
        action.guard&.deactivation? && !action.guard.cancelled?
    end

    def self.queue_for(action, by:)
      return nil unless wanted_for?(action)

      guard = action.guard
      transaction(requires_new: true) do
        create!(case_id: action.case_id, subject_id: action.target_user_id, guard_id: guard.id,
          queued_by: by, deactivated_at: already_deactivated_at(guard))
      end
    rescue ActiveRecord::RecordNotUnique
      nil
    end

    def self.already_deactivated_at(guard)
      return nil unless guard.held? && !guard.dry_run? && !guard.scheduled?

      guard.opened_at
    end

    def self.for_cases(case_ids) = where(case_id: case_ids).oldest_first

    def created? = coppabot_id.present?
    def scheduled_sent? = scheduled_sent_at.present?
    def deactivation_sent? = deactivated_sent_at.present?
    def gave_up? = gave_up_at.present?
    def failing? = last_error.present?

    def stage
      return "failed" if gave_up?
      return "deactivated" if deactivation_sent?
      return "schedule_cancelled" if schedule_cancel_sent_at.present?
      return "scheduled" if scheduled_sent?
      return "created" if created?

      "queued"
    end

    def retry!
      self.class.where(id: id).update_all(gave_up_at: nil, attempts: 0, next_attempt_at: Time.current,
        updated_at: Time.current)
    end
  end
end
