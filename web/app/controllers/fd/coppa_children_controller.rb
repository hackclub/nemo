module Fd
  class CoppaChildrenController < BaseController
    permit "case.act", on: -> { Case.find(params[:case_id]) }

    def retry
      kase = Case.find(params[:case_id])
      child = CoppaChild.find_by(id: params[:id], case_id: kase.family_ids)
      return redirect_to(fd_case_path(kase, tab: "actions"), alert: "COPPABot record not found") if child.nil?

      child.retry!
      redirect_to fd_case_path(kase, tab: "actions"), notice: "Sending to COPPABot again"
    end
  end
end
