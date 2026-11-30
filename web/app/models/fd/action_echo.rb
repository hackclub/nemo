module Fd
  class ActionEcho
    def self.write!(kase, actions, by:)
      CaseChat.create!(
        case_id: kase.id,
        author_user_id: by,
        body: body_for(actions),
        source_app: Audit::SOURCE_APP,
        mirrored_as: (SlackPost.claimable?(kase.id, by) ? "user" : nil)
      )
    end

    def self.body_for(actions)
      actions = Array(actions)
      action = actions.first
      member_ids = actions.select(&:targets_member?).map(&:target_user_id).uniq
      target = member_ids.any? ? member_ids.map { |user_id| "<@#{user_id}>" }.join(", ") : "a thread"
      label = actions.map(&:type_key).uniq.map do |key|
        FdHelper::ACTION_LABELS.fetch(key) { key.tr("_", " ").capitalize }
      end.join(", ")
      lines = ["#{label} logged on #{target}"]
      lines[-1] += ": #{action.reason}" if action.reason.presence
      lines << "How Was This Solved? #{action.solution}" if action.solution.presence
      lines.join("
")
    end
  end
end
