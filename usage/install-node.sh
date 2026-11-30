#!/bin/sh
# Node and ccusage for this user, without root: ~/.local/opt/node-<version>-<os>-<arch>/ (ccusage reads the
# local Claude Code and Codex logs and prices them like the API). Safe to run again.
# The .tar.gz build (every platform has one; .tar.xz needs xz, which minimal systems lack), Linux or macOS.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
say() { python3 "$HERE/../altention/say.py" --plugin "$HERE" "$@" 2>/dev/null || echo "$*"; }  # (the usage plugin's words; when python3 itself fails, the key and its fields as they are)
V=v22.12.0
case "$(uname -s)" in Linux) O=linux ;; Darwin) O=darwin ;; *) say usage.node_os os="$(uname -s)"; exit 1 ;; esac
case "$(uname -m)" in aarch64|arm64) A=arm64 ;; x86_64) A=x64 ;; *) say usage.node_arch arch="$(uname -m)"; exit 1 ;; esac
D="$HOME/.local/opt/node-$V-$O-$A"
if [ ! -x "$D/bin/node" ]; then
  mkdir -p "$HOME/.local/opt"
  U="https://nodejs.org/dist/$V/node-$V-$O-$A.tar.gz"
  T="$HOME/.local/opt/.node-$V-$O-$A.tar.gz.part"
  curl -fsSL -o "$T" "$U" || { rm -f "$T"; say usage.node_download url="$U"; exit 1; }
  tar xzf "$T" -C "$HOME/.local/opt" || { rm -f "$T"; say usage.node_unpack; exit 1; }
  rm -f "$T"
fi
if [ ! -x "$D/bin/ccusage" ]; then
  PATH="$D/bin:$PATH" npm install -g --silent ccusage@20 >/dev/null 2>&1 || { say usage.node_ccusage cmd="PATH=$D/bin:\$PATH npm install -g ccusage@20"; exit 1; }
fi
say usage.node_versions node="$("$D/bin/node" -v)" ccusage="$(PATH="$D/bin:$PATH" "$D/bin/ccusage" --version 2>/dev/null)"
