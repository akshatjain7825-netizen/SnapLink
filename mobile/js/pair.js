const pairPill = document.getElementById("pair-pill");
const pairHeading = document.getElementById("pair-heading");
const pairDescription = document.getElementById("pair-description");
const pairForm = document.getElementById("pair-form");
const deviceNameInput = document.getElementById("device-name-input");
const pairSubmitBtn = document.getElementById("pair-submit-btn");
const pairError = document.getElementById("pair-error");
const pairSuccess = document.getElementById("pair-success");

const params = new URLSearchParams(window.location.search);
const token = (params.get("token") || "").trim();

function setPill(state, label) {
  pairPill.className = `pill pill-${state}`;
  pairPill.textContent = label;
}

function showError(msg) {
  pairError.textContent = msg;
  pairError.classList.remove("hidden");
}

async function checkToken() {
  if (!token) {
    setPill("error", "Missing Token");
    pairHeading.textContent = "Invalid Pairing URL";
    pairDescription.textContent = "Scan a fresh pairing QR code on the Windows SnapLink app.";
    return;
  }

  try {
    const resp = await fetch(`/api/v1/pair/info?token=${encodeURIComponent(token)}`, {
      cache: "no-store",
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.valid) {
      setPill("error", "Expired / Invalid");
      pairHeading.textContent = "Pairing Link Expired";
      pairDescription.textContent = "Generate a fresh QR code in SnapLink on Windows and scan again.";
      return;
    }

    setPill("ok", "Ready to Pair");
    pairHeading.textContent = `Pair with ${data.server_name || "Windows Laptop"}`;
    pairDescription.textContent = "Confirm a name for this phone, then approve the prompt on your laptop.";
    pairForm.classList.remove("hidden");
  } catch (err) {
    setPill("error", "Unreachable");
    pairHeading.textContent = "Cannot Reach Receiver";
    showError(err instanceof Error ? err.message : "Network error.");
  }
}

pairForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  pairError.classList.add("hidden");

  const deviceName = deviceNameInput.value.trim() || "Android Phone";
  pairSubmitBtn.disabled = true;
  pairSubmitBtn.textContent = "Waiting for Windows Approval...";

  try {
    const resp = await fetch("/api/v1/pair/complete", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-SnapLink-Protocol": "1.0",
      },
      body: JSON.stringify({ token, device_name: deviceName }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.error_message || `Pairing failed (HTTP ${resp.status})`);
    }

    setPill("ok", "Paired");
    pairForm.classList.add("hidden");
    pairSuccess.classList.remove("hidden");
    setTimeout(() => {
      window.location.replace("/");
    }, 900);
  } catch (err) {
    setPill("error", "Failed");
    showError(err instanceof Error ? err.message : "Pairing request failed.");
    pairSubmitBtn.disabled = false;
    pairSubmitBtn.textContent = "Request Pairing";
  }
});

checkToken();
