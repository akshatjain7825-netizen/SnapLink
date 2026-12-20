# Manual Verification — Milestone 7 (Auto-Copy PC Text, Clipboard Sync & Shortcuts)

Verify physical Windows 11 + Android phone behavior for Features 17, 20, and auto-copy of PC→Phone text.

## M7-1: Automatic Copy When Sending Text PC → Phone
1. Open SnapLink on Windows → **Transfers** tab, select your paired phone, type a snippet, and click **Send Text / Link to Phone**.
2. On Android Chrome/PWA → **Inbox**, ensure **Auto-copy incoming PC text to phone clipboard** is checked.
3. **Expected:**
   - If Chrome has foreground focus or Clipboard permission allowed for your origin, SnapLink automatically copies the text to Android's clipboard (`"Auto-copied text from Windows"`) without clicking **Copy Text**!
   - If Chrome blocks background `navigator.clipboard.writeText` without a user gesture, SnapLink displays `"Windows text ready — tap anywhere or tap 'Copy Text'"` and copies on your very next tap.

## M7-2: Opt-In Bidirectional Clipboard Sync
1. Open SnapLink Windows → **Settings → Opt-In Clipboard Sync**.
2. Confirm it is **OFF by default**. Enable it, choose **Target phone**, set **Bidirectional (PC ↔ Phone)**, and click **Save & Apply Settings**.
3. Copy `"Hello from Windows 11"` (`Ctrl+C`) on your laptop -> within ~5 seconds on Android Inbox tap **Copy Latest PC Clip** (or verify auto-copy) and confirm it pastes cleanly without creating an echo loop back to Windows.
4. Copy `"Hello from Android"` on your phone -> tap **Send Phone Clipboard to PC** -> press `Ctrl+V` in Notepad on Windows and confirm exact Unicode text pastes.
5. Click **Pause Sync** (or revoke the phone in **Devices**) -> verify syncing halts immediately.

## M7-3: Keyboard Shortcuts
1. On SnapLink Windows, press `Ctrl+Shift+H` -> switches to **History**; press `Ctrl+Shift+L` -> re-copies the latest item.
2. In **Settings → Keyboard Shortcuts**, try setting a shortcut to `Ctrl+C` or `Ctrl+V` -> verify SnapLink rejects reserved clipboard shortcuts.
3. Optionally enable **Register system-wide Windows hotkeys**, click **Save & Apply**, minimize SnapLink, and test `Ctrl+Shift+S` from Notepad to restore SnapLink.
