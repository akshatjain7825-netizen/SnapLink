/**
 * Inbox controller for receiving scoped Laptop -> Phone file/image/text/link offers.
 */

function isHttpUrl(value) {
  try {
    const parsed = new URL((value || "").trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

function triggerBrowserSave(blob, filename) {
  const objUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objUrl;
  link.download = filename || "snaplink-download";
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objUrl), 10000);
}

export function createInboxController({
  transferClient,
  isAuthenticatedFn,
  onUnauthorized,
  onToast,
}) {
  const listEl = document.getElementById("inbox-list");
  const metaEl = document.getElementById("inbox-meta");
  const errorEl = document.getElementById("inbox-error");
  const refreshBtn = document.getElementById("inbox-refresh-btn");
  const showAllChk = document.getElementById("inbox-show-all");
  const autoCopyChk = document.getElementById("inbox-auto-copy");
  const syncStatusLabel = document.getElementById("sync-status-label");
  const syncCopyPcBtn = document.getElementById("sync-copy-pc-btn");
  const syncPushPhoneBtn = document.getElementById("sync-push-phone-btn");
  const inboxTabBtn = document.querySelector('#mode-tabs .mode-tab[data-mode="inbox"]');

  let offers = [];
  let pollTimer = null;
  let busyIds = new Set();
  const attemptedAutoCopyIds = new Set();
  let lastSyncEventId = null;
  let latestPcClip = null;
  let pendingGestureCopy = null; // { kind: "offer" | "sync", offer?, text?, eventId? }

  if (autoCopyChk) {
    try {
      const savedPref = localStorage.getItem("snaplink_auto_copy_inbox");
      if (savedPref === "0") autoCopyChk.checked = false;
    } catch {
      // Ignore storage unavailable
    }
    autoCopyChk.addEventListener("change", () => {
      try {
        localStorage.setItem("snaplink_auto_copy_inbox", autoCopyChk.checked ? "1" : "0");
      } catch {
        // Ignore
      }
    });
  }

  function setError(msg) {
    if (!msg) {
      errorEl.textContent = "";
      errorEl.classList.add("hidden");
      return;
    }
    errorEl.textContent = msg;
    errorEl.classList.remove("hidden");
  }

  function updateTabBadge() {
    if (!inboxTabBtn) return;
    const pendingCount = offers.filter((o) =>
      ["pending", "downloading", "downloaded"].includes(o.status)
    ).length;
    inboxTabBtn.textContent = pendingCount > 0 ? `Inbox (${pendingCount})` : "Inbox";
  }

  async function tryAutoCopyOffer(offer) {
    if (!autoCopyChk?.checked) return;
    if (!offer || !["pending", "downloaded"].includes(offer.status)) return;
    if (!["text", "url"].includes(offer.kind) || !offer.text_content) return;
    if (attemptedAutoCopyIds.has(offer.offer_id)) return;
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") return;

    attemptedAutoCopyIds.add(offer.offer_id);
    try {
      await navigator.clipboard.writeText(offer.text_content);
      await transferClient.acknowledgeOffer(offer.offer_id, "acknowledged");
      offer.status = "acknowledged";
      updateTabBadge();
      if (onToast) onToast("Auto-copied text from Windows");
    } catch {
      // Android browsers require a foreground user gesture when Clipboard permission isn't pre-granted
      pendingGestureCopy = { kind: "offer", offer };
      setError("Windows text ready — tap anywhere or tap 'Copy Text' to copy to phone clipboard.");
    }
  }

  async function refreshSyncState() {
    if (!isAuthenticatedFn()) {
      latestPcClip = null;
      if (syncStatusLabel) syncStatusLabel.textContent = "Disconnected";
      if (syncCopyPcBtn) syncCopyPcBtn.disabled = true;
      if (syncPushPhoneBtn) syncPushPhoneBtn.disabled = true;
      return;
    }
    try {
      const syncState = await transferClient.getClipboardSyncLatest();
      latestPcClip = syncState.latest || null;
      if (!syncState.enabled || !syncState.eligible) {
        if (syncStatusLabel) syncStatusLabel.textContent = syncState.reason || "Disabled";
        if (syncCopyPcBtn) syncCopyPcBtn.disabled = true;
        if (syncPushPhoneBtn) syncPushPhoneBtn.disabled = true;
        return;
      }
      if (syncStatusLabel) {
        syncStatusLabel.textContent = `Active (${syncState.direction})`;
      }
      if (syncCopyPcBtn) syncCopyPcBtn.disabled = !latestPcClip;
      if (syncPushPhoneBtn) {
        syncPushPhoneBtn.disabled = !["phone_to_pc", "both"].includes(syncState.direction);
      }

      if (
        latestPcClip &&
        latestPcClip.event_id &&
        latestPcClip.event_id !== lastSyncEventId &&
        autoCopyChk?.checked &&
        navigator.clipboard?.writeText
      ) {
        lastSyncEventId = latestPcClip.event_id;
        try {
          await navigator.clipboard.writeText(latestPcClip.text);
          if (onToast) onToast("Synced Windows clipboard to phone");
        } catch {
          pendingGestureCopy = { kind: "sync", text: latestPcClip.text, eventId: latestPcClip.event_id };
        }
      }
    } catch {
      // Keep UI quiet on background sync poll failures
    }
  }

  document.addEventListener("pointerdown", async () => {
    if (!pendingGestureCopy || !navigator.clipboard?.writeText) return;
    const item = pendingGestureCopy;
    pendingGestureCopy = null;
    try {
      if (item.kind === "offer" && item.offer?.text_content) {
        await navigator.clipboard.writeText(item.offer.text_content);
        await transferClient.acknowledgeOffer(item.offer.offer_id, "acknowledged");
        setError("");
        if (onToast) onToast("Copied text from Windows");
        refresh();
      } else if (item.kind === "sync" && item.text) {
        await navigator.clipboard.writeText(item.text);
        if (onToast) onToast("Synced Windows clipboard to phone");
      }
    } catch {
      // Ignore if still blocked
    }
  });

  async function refresh() {
    if (!isAuthenticatedFn()) {
      offers = [];
      updateTabBadge();
      render();
      refreshSyncState();
      return;
    }
    try {
      setError("");
      offers = await transferClient.listInboxOffers(Boolean(showAllChk?.checked));
      for (const offer of offers) {
        await tryAutoCopyOffer(offer);
      }
      updateTabBadge();
      render();
      refreshSyncState();
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) {
        onUnauthorized();
      }
      setError(err instanceof Error ? err.message : "Could not check inbox.");
    }
  }

  async function handleDownload(offer) {
    if (busyIds.has(offer.offer_id)) return;
    busyIds.add(offer.offer_id);
    setError("");
    offer._localProgress = 0;
    render();
    try {
      const { blob } = await transferClient.downloadOfferBlob(offer.offer_id, {
        onProgress: (loaded, total) => {
          offer._localProgress = total > 0 ? Math.round((loaded / total) * 100) : 0;
          render();
        },
      });
      triggerBrowserSave(blob, offer.title);
      await transferClient.acknowledgeOffer(offer.offer_id, "acknowledged");
      if (onToast) onToast(`Saved '${offer.title}' from Windows`);
      await refresh();
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) {
        onUnauthorized();
      }
      setError(err instanceof Error ? err.message : "Download failed.");
      await refresh();
    } finally {
      busyIds.delete(offer.offer_id);
      render();
    }
  }

  async function handleCopyText(offer) {
    if (!offer.text_content) return;
    setError("");
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(offer.text_content);
      } else {
        throw new Error("Clipboard write permission unavailable; copy text manually below.");
      }
      await transferClient.acknowledgeOffer(offer.offer_id, "acknowledged");
      if (onToast) onToast("Copied Windows text to phone clipboard");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not copy text to clipboard.");
    }
  }

  async function handleDecline(offer) {
    setError("");
    try {
      await transferClient.acknowledgeOffer(offer.offer_id, "declined");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Decline failed.");
    }
  }

  function render() {
    listEl.innerHTML = "";
    const activeCount = offers.filter((o) =>
      ["pending", "downloading", "downloaded"].includes(o.status)
    ).length;
    metaEl.textContent = `${activeCount} pending`;

    if (!isAuthenticatedFn()) {
      const empty = document.createElement("div");
      empty.className = "queue-item";
      empty.textContent = "Pair this phone to receive files and links from Windows.";
      listEl.appendChild(empty);
      return;
    }

    if (offers.length === 0) {
      const empty = document.createElement("div");
      empty.className = "queue-item";
      empty.textContent = "Inbox is empty. Send files or text from SnapLink on Windows to view here.";
      listEl.appendChild(empty);
      return;
    }

    for (const offer of offers) {
      const card = document.createElement("div");
      card.className = "queue-item";

      const title = document.createElement("div");
      title.className = "queue-item-title";
      title.textContent = `[${(offer.kind || "file").toUpperCase()}] ${offer.title}`;
      card.appendChild(title);

      const kb = ((offer.file_size || 0) / 1024).toFixed(1);
      const sub = document.createElement("div");
      sub.className = "queue-item-status";
      if (offer.status === "acknowledged") {
        sub.classList.add("status-done");
      } else if (["declined", "canceled", "expired", "source_missing", "source_changed"].includes(offer.status)) {
        sub.classList.add("status-error");
      }
      const progText =
        typeof offer._localProgress === "number" && busyIds.has(offer.offer_id)
          ? ` · Downloading ${offer._localProgress}%`
          : "";
      sub.textContent = `From Windows Receiver · ${kb} KB · ${offer.status}${progText}`;
      card.appendChild(sub);

      if ((offer.kind === "text" || offer.kind === "url") && offer.text_content) {
        const pre = document.createElement("pre");
        pre.className = "inbox-text-preview";
        pre.textContent = offer.text_content;
        card.appendChild(pre);
      }

      const actions = document.createElement("div");
      actions.className = "inbox-actions";
      const isActionable = ["pending", "downloading", "downloaded"].includes(offer.status);

      if (isActionable && (offer.kind === "text" || offer.kind === "url")) {
        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.className = "btn btn-primary compact-btn";
        copyBtn.textContent = "Copy Text";
        copyBtn.addEventListener("click", () => handleCopyText(offer));
        actions.appendChild(copyBtn);

        if (offer.kind === "url" && isHttpUrl(offer.text_content)) {
          const openLink = document.createElement("a");
          openLink.className = "btn btn-secondary compact-btn";
          openLink.href = offer.text_content.trim();
          openLink.target = "_blank";
          openLink.rel = "noopener noreferrer";
          openLink.textContent = "Open Link";
          actions.appendChild(openLink);
        }
      } else if (isActionable) {
        const dlBtn = document.createElement("button");
        dlBtn.type = "button";
        dlBtn.className = "btn btn-primary compact-btn";
        dlBtn.disabled = busyIds.has(offer.offer_id);
        dlBtn.textContent = busyIds.has(offer.offer_id) ? "Downloading..." : "Download";
        dlBtn.addEventListener("click", () => handleDownload(offer));
        actions.appendChild(dlBtn);
      }

      if (isActionable) {
        const decBtn = document.createElement("button");
        decBtn.type = "button";
        decBtn.className = "btn btn-secondary compact-btn";
        decBtn.textContent = "Decline";
        decBtn.addEventListener("click", () => handleDecline(offer));
        actions.appendChild(decBtn);
      }

      if (actions.childElementCount > 0) {
        card.appendChild(actions);
      }
      listEl.appendChild(card);
    }
  }

  function startPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(() => {
      if (document.visibilityState === "visible" && isAuthenticatedFn()) {
        refresh();
      }
    }, 5000);
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", refresh);
  }
  if (showAllChk) {
    showAllChk.addEventListener("change", refresh);
  }
  if (syncCopyPcBtn) {
    syncCopyPcBtn.addEventListener("click", async () => {
      if (!latestPcClip?.text) return;
      try {
        await navigator.clipboard.writeText(latestPcClip.text);
        if (onToast) onToast("Copied latest PC clipboard to phone");
      } catch {
        setError("Phone browser denied clipboard write.");
      }
    });
  }
  if (syncPushPhoneBtn) {
    syncPushPhoneBtn.addEventListener("click", async () => {
      if (!navigator.clipboard || typeof navigator.clipboard.readText !== "function") {
        setError("Clipboard read API unavailable in this mobile browser.");
        return;
      }
      try {
        setError("");
        const text = await navigator.clipboard.readText();
        if (!text) {
          setError("Phone clipboard text is empty.");
          return;
        }
        await transferClient.pushClipboardToPc({ text, eventId: `clip-${Date.now()}` });
        if (onToast) onToast("Sent phone clipboard to Windows");
      } catch (err) {
        setError(err instanceof Error ? err.message : "Could not read phone clipboard.");
      }
    });
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && isAuthenticatedFn()) {
      refresh();
    }
  });

  startPolling();

  return {
    refresh,
    startPolling,
    stopPolling,
  };
}
