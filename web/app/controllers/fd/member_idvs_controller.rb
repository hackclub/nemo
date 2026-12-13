module Fd
  class MemberIdvsController < BaseController
    permit "case.read"

    def show
      result = IdvCheck.for(params[:member_id].to_s.upcase)

      render partial: "fd/members/remote_fact", layout: false, locals: {
        id: "member-idv", label: "IDV", text: result&.label || "n/a",
        none: result.nil? || !result.found?, tone: helpers.idv_tone(result), src: nil
      }
    end
  end
end
