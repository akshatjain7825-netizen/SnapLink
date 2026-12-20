/**
 * Device-scoped mobile History controller: search, filter, and metadata removal.
 */

export function createHistoryController({
  transferClient,
  isAuthenticatedFn,
  onUnauthorized,
}) {
  const listEl = document.getElementById("history-list");
  const searchInput = document.getElementById("history-search-input");
  const kindFilter = document.getElementById("history-kind-filter");
  const dirFilter = document.getElementById("history-dir-filter");
  const refreshBtn = document.getElementById("history-refresh-btn");
  const errorEl = document.getElementById("history-error");

  let items = [];

  function setError(msg) {
    if (!msg) {
      errorEl.textContent = "";
      errorEl.classList.add("hidden");
      return;
    }
    errorEl.textContent = msg;
    errorEl.classList.remove("hidden");
  }

  async function refresh() {
    if (!isAuthenticatedFn()) {
      items = [];
      render();
      return;
    }
    try {
      setError("");
      items = await transferClient.fetchHistory({
        direction: dirFilter?.value || "",
        kind: kindFilter?.value || "",
        q: searchInput?.value.trim() || "",
        limit: 40,
      });
      render();
    } catch (err) {
      if (err?.code === "unauthorized" && onUnauthorized) {
        onUnauthorized();
      }
      setError(err instanceof Error ? err.message : "Could not load history.");
    }
  }

  function render() {
    listEl.innerHTML = "";
    if (!isAuthenticatedFn()) {
      const empty = document.createElement("div");
      empty.className = "queue-item";
      empty.textContent = "Pair this phone to view its transfer history.";
      listEl.appendChild(empty);
      return;
    }

    if (items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "queue-item";
      empty.textContent = "No history entries found for this device.";
      listEl.appendChild(empty);
      return;
    }

    for (const item of items) {
      const card = document.createElement("div");
      card.className = "queue-item";

      const dirLabel = item.direction === "outbound" ? "PC → Phone" : "Phone → PC";
      const title = document.createElement("div");
      title.className = "queue-item-title";
      title.textContent = `[${dirLabel} · ${(item.kind || "file").toUpperCase()}] ${item.title}`;
      card.appendChild(title);

      const kb = ((item.file_size || 0) / 1024).toFixed(1);
      const sub = document.createElement("div");
      sub.className = "queue-item-status";
      if (item.status === "success") {
        sub.classList.add("status-done");
      } else if (item.status === "error" || item.status === "declined") {
        sub.classList.add("status-error");
      }
      const clipStr = item.clipboard_status ? ` · Clip: ${item.clipboard_status}` : "";
      sub.textContent = `${item.status} · ${kb} KB${clipStr}`;
      card.appendChild(sub);

      if (item.text_content) {
        const pre = document.createElement("pre");
        pre.className = "inbox-text-preview";
        pre.textContent = item.text_content;
        card.appendChild(pre);
      }

      const actions = document.createElement("div");
      actions.className = "inbox-actions";
      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "btn btn-secondary compact-btn";
      rmBtn.textContent = "Remove Record";
      rmBtn.addEventListener("click", async () => {
        try {
          await transferClient.deleteHistoryRecord(item.transfer_id, item.direction || "inbound");
          await refresh();
        } catch (err) {
          setError(err instanceof Error ? err.message : "Could not remove record.");
        }
      });
      actions.appendChild(rmBtn);
      card.appendChild(actions);

      listEl.appendChild(card);
    }
  }

  let debounce = null;
  if (searchInput) {
    searchInput.addEventListener("input", () => {
      clearTimeout(debounce);
      debounce = setTimeout(refresh, 220);
    });
  }
  if (kindFilter) kindFilter.addEventListener("change", refresh);
  if (dirFilter) dirFilter.addEventListener("change", refresh);
  if (refreshBtn) refreshBtn.addEventListener("click", refresh);

  return { refresh };
}
