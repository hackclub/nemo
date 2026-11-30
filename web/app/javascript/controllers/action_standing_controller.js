import { Controller } from "@hotwired/stimulus"

export default class extends Controller {
  static values = { url: String }
  static targets = ["fields", "expiry", "start", "channel", "locks", "targetFields", "standing", "why", "deactivation", "submit", "also"]

  connect() {
    this.toggleFields()
    this.toggleKindFields()
  }

  reloadStanding() {
    const frame = this.element.querySelector("turbo-frame#action-standing")
    const form = this.element.querySelector("form")
    if (!frame || !form) return

    const targets = new FormData(form).getAll("target_user_ids[]")
    const params = new URLSearchParams({ target_user_id: targets.length === 1 ? targets[0] : "" })
    frame.src = `${this.urlValue}?${params}`
    frame.reload()
  }

  toggleFields() {
    if (this.hasFieldsTarget) {
      const selectedGuard = this.element.querySelector('input[name="standing_guard_id"]:checked')
      this.fieldsTarget.hidden = Boolean(selectedGuard && selectedGuard.value)
    }
    this.toggleDeactivation()
  }

  toggleKindFields() {
    const kind = this.selectedKind()
    if (!kind) return

    const onThread = kind.dataset.lock === "true"

    if (this.hasExpiryTarget) {
      this.expiryTarget.hidden = onThread || kind.dataset.expires !== "true"
    }
    if (this.hasStartTarget) {
      this.startTarget.hidden = onThread || kind.dataset.deactivates !== "true"
    }
    if (this.hasChannelTarget) {
      this.channelTarget.hidden = onThread || kind.dataset.channel !== "true"
    }
    if (this.hasLocksTarget) this.locksTarget.hidden = !onThread
    if (this.hasAlsoTarget) this.toggleAlso(kind.value, onThread)
    if (this.hasTargetFieldsTarget) this.targetFieldsTarget.hidden = onThread
    if (this.hasStandingTarget) this.standingTarget.hidden = onThread
    for (const why of this.whyTargets) why.hidden = onThread
    this.toggleDeactivation()
  }

  toggleAlso(kindKey, onThread) {
    this.alsoTarget.hidden = onThread
    for (const option of this.alsoTarget.querySelectorAll("[data-kind]")) {
      const same = option.dataset.kind === kindKey
      option.hidden = same
      if (same || onThread) option.querySelector("input").checked = false
    }
  }

  toggleDeactivation() {
    const kind = this.selectedKind()
    const frame = this.element.querySelector("turbo-frame#action-standing")
    const fieldsShown = !this.hasFieldsTarget || !this.fieldsTarget.hidden
    const deactivates = Boolean(kind && kind.dataset.deactivates === "true" && fieldsShown &&
      frame?.dataset.deactivated !== "true")

    const start = deactivates ? this.startText() : null

    if (this.hasDeactivationTarget) {
      this.deactivationTarget.hidden = !deactivates
      const count = this.targetCount()
      const name = count > 1 ? `${count} accounts` : this.targetName() || "the account"
      this.deactivationTarget.textContent = start ? `Deactivates ${name} on ${start}` : `Deactivates ${name}`
    }
    if (this.hasSubmitTarget) {
      this.submitTarget.value = start ? "Log and schedule deactivation" : deactivates ? "Log and deactivate" : "Log"
    }
  }

  startText() {
    if (!this.hasStartTarget) return null

    const date = this.startTarget.querySelector('input[name="starts_on"]')?.value
    if (!date) return null

    const time = this.startTarget.querySelector('input[name="starts_time"]')?.value || "00:00"
    return `${date} ${time} ${this.startTarget.dataset.zone || "UTC"}`
  }

  selectedKind() {
    return this.element.querySelector('select[name="type_key"]')?.selectedOptions[0]
  }

  targetCount() {
    if (!this.hasTargetFieldsTarget) return 0

    return this.targetFieldsTarget.querySelectorAll(".token").length
  }

  targetName() {
    if (!this.hasTargetFieldsTarget) return null

    return this.targetFieldsTarget.querySelector(".token-label")?.textContent?.trim() || null
  }
}
