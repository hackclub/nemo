module Fd
  class MemberHackatimesController < BaseController
    permit "case.read"

    def show
      result = HackatimeTrust.for(params[:member_id].to_s.upcase)

      render partial: "fd/members/remote_fact", layout: false, locals: {
        id: "member-hackatime", label: "Hackatime trust", text: result&.label || "n/a",
        none: result.nil? || !result.found?, tone: helpers.hackatime_trust_tone(result), src: nil
      }
    end
  end
end
