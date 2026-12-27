module VerificationHelper
  TRUST_TONES = { "blue" => "state-info", "green" => "state-good", "yellow" => "state-warn",
                  "red" => "state-crit" }.freeze
  IDV_TONES = { "verified_eligible" => "state-good" }.freeze

  def hackatime_trust_tone(result) = TRUST_TONES[result&.level]

  def idv_tone(result) = IDV_TONES[result&.status]
end
