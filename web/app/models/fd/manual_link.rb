module Fd
  class ManualLink < ApplicationRecord
    self.table_name = "fd.member_link_manual"

    NOTE_LIMIT = 500

    def self.pair(user_id, other_user_id) = LinkVerdict.pair(user_id, other_user_id)

    def self.for_member(user_id)
      where("? IN (a_user_id, b_user_id)", user_id).order(added_at: :desc, id: :desc)
    end

    def self.of(user_id, other_user_id)
      a, b = pair(user_id, other_user_id)
      find_by(a_user_id: a, b_user_id: b)
    end

    def audit_entity_type = "member_link_manual"

    def other_id(user_id) = user_id == a_user_id ? b_user_id : a_user_id

    def audit_attributes = { "a_user_id" => a_user_id, "b_user_id" => b_user_id, "added_by" => added_by, "note" => note }
  end
end
