module Fd
  class MemberStanding
    WEIGHT = Action::SEVERITY_ORDER

    def initialize(record, at: Time.current)
      @record = record
      @at = at
    end

    attr_reader :record, :at

    def priors
      record.priors
    end

    def in_force
      @in_force ||= record.guards
        .sort_by { |guard| [weight_of(guard.kind), -guard.opened_at.to_i] }
    end

    def worst
      in_force.first
    end

    def reversed
      record.reversed_actions
    end

    def open_case
      record.open_case
    end

    def holder_ids
      open_case&.assignee_user_ids || []
    end

    def holder_id
      holder_ids.first
    end

    def cases
      record.subject_cases.size
    end

    def logged_in
      record.logged_cases.size
    end

    def cases_named
      record.cases_named
    end

    def actions
      record.action_groups.size
    end

    def clean?
      !record.anything? && record.actions.empty?
    end

    def anything_in_force?
      in_force.any?
    end

    def lifts_at
      worst&.expires_at
    end

    private

    def weight_of(kind)
      WEIGHT.index(kind) || WEIGHT.size
    end
  end
end
