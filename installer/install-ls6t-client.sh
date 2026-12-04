#!/bin/sh
# install-ls6t-client.sh - the ls6t client on a Mac or Linux computer, with nothing else to install (as phnt's
# client installer, phnt 2026.12.03.16). Attached to every release; run it with one line in Terminal:
#
#   curl -fsSL https://github.com/feranick/labspec_translator/releases/latest/download/install-ls6t-client.sh | sh
#
# Options go to the client's own `install`, after `sh -s --`, e.g.
#   curl -fsSL .../install-ls6t-client.sh | sh -s -- --apps codex,gemini
#
# It picks the single executable for this computer (no Node.js needed), downloads it from the same release, checks its
# SHA-256, puts it in ~/.ls6t-client/bin/ls6t-client and runs `ls6t-client install`, which adds the 'ls6t-raman'
# entry to the chat apps found (ChatGPT / Codex, Gemini CLI, LM Studio and Bionic, Claude Code, Cursor; the Claude
# desktop app has its one-click extension instead). LS6T_CLIENT_BASE overrides the download address (the tests).
set -eu

BASE="${LS6T_CLIENT_BASE:-https://github.com/feranick/labspec_translator/releases/latest/download}"
case "$(uname -s)-$(uname -m)" in
  Darwin-arm64) T=macos-arm64 ;;
  Darwin-x86_64) T=macos-x64 ;;
  Linux-x86_64) T=linux-x64 ;;
  *)
    echo "ls6t client: no single executable for $(uname -s) $(uname -m)." >&2
    echo "Use the Python client instead: USER_GUIDE.md, section 1c." >&2
    exit 1 ;;
esac

DIR="${HOME}/.ls6t-client/bin"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT INT TERM

echo "ls6t client: downloading ls6t-client-$T from $BASE"
curl -fsSL "$BASE/ls6t-client-$T.gz" -o "$TMP/ls6t-client.gz"
curl -fsSL "$BASE/ls6t-client-$T.sha256" -o "$TMP/ls6t-client.sha256"
gunzip -f "$TMP/ls6t-client.gz"

WANT="$(awk '{print $1; exit}' "$TMP/ls6t-client.sha256")"
if command -v shasum >/dev/null 2>&1; then
  GOT="$(shasum -a 256 "$TMP/ls6t-client" | awk '{print $1}')"
else
  GOT="$(sha256sum "$TMP/ls6t-client" | awk '{print $1}')"
fi
if [ -z "$WANT" ] || [ "$WANT" != "$GOT" ]; then
  echo "ls6t client: the download's SHA-256 does not match the release's ($GOT, expected $WANT): nothing installed." >&2
  exit 1
fi

mkdir -p "$DIR"
chmod 700 "$HOME/.ls6t-client" 2>/dev/null || true
mv -f "$TMP/ls6t-client" "$DIR/ls6t-client"
chmod 755 "$DIR/ls6t-client"
if command -v xattr >/dev/null 2>&1; then
  xattr -d com.apple.quarantine "$DIR/ls6t-client" 2>/dev/null || true
fi

echo "ls6t client: installed in $DIR/ls6t-client"
exec "$DIR/ls6t-client" install "$@"
