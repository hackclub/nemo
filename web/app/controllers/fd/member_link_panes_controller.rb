module Fd
  class MemberLinkPanesController < BaseController
    permit "member.links"

    def show
      user_id = params[:member_id].to_s.upcase
      links = MemberLink.for_member(user_id)
      detected_ids = links.map(&:other_id)
      manual_links = ManualLink.for_member(user_id).reject { |manual| detected_ids.include?(manual.other_id(user_id)) }
      linked_ids = detected_ids + manual_links.map { |manual| manual.other_id(user_id) }
      cluster_members = MemberLink.cluster_members(user_id, except: linked_ids)
      verdicts = LinkVerdict.for_pairs(linked_ids.map { |other_id| [user_id, other_id] })
      visible_member_ids = cluster_members.keys.first(MemberLink::CLUSTER_MEMBER_LIMIT)
      names = Names.for([user_id] + linked_ids + visible_member_ids + verdicts.values.map(&:decided_by) +
        manual_links.map(&:added_by))
      @names = names

      AccessLog.record!(actor: current_account, subject_user_id: user_id,
        field_class: "links")

      render partial: "fd/members/links", layout: false,
        locals: { user_id: user_id, links: links, manual_links: manual_links, cluster_members: cluster_members, names: names,
                  verdicts: verdicts, cluster_of: MemberLink.cluster_of(user_id) }
    end
  end
end
