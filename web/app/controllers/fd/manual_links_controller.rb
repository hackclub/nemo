module Fd
  class ManualLinksController < BaseController
    permit "case.open"

    MEMBER_ID = /\A[UW][A-Z0-9]{2,}\z/

    def create
      error = validation_error
      return redirect_to(back, alert: error) if error

      a, b = pair
      writing do
        link = ManualLink.create!(a_user_id: a, b_user_id: b, added_by: current_account.user_id, note: note)
        audit(link, "added", before: nil, after: link.audit_attributes, subject_user_id: b)
      end
      redirect_to back, notice: "Link added"
    end

    def destroy
      link = ManualLink.find(params[:id])
      writing do
        link.destroy!
        audit(link, "removed", before: link.audit_attributes, after: nil, subject_user_id: link.b_user_id)
      end
      redirect_to back, notice: "Link removed"
    end

    private

    def pair = ManualLink.pair(params[:a].to_s.strip.upcase, params[:b].to_s.strip.upcase)

    def note = params[:note].to_s.strip.presence

    def validation_error
      a, b = pair
      return "Select two accounts" unless a.match?(MEMBER_ID) && b.match?(MEMBER_ID) && a != b
      return "Unknown account" unless Member.where(user_id: [a, b]).count == 2
      return "Note too long" if note && note.length > ManualLink::NOTE_LIMIT
      return "Link exists" if ManualLink.exists?(a_user_id: a, b_user_id: b) || MemberLink.exists?(a_user_id: a, b_user_id: b)

      nil
    end

    def back
      requested_path = params[:back].to_s
      requested_path.start_with?("/fd/") ? requested_path : fd_links_path(view: "manual")
    end
  end
end
