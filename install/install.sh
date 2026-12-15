#!/usr/bin/env bash
# macOS (Squirrel 鼠须管) / Linux (fcitx5-rime) 一键安装或升级万象拼音 + 语法模型 + 配置/词库。
set -euo pipefail

WANXIANG_VERSION="v18.4.0"
UPDATE_MODEL=0
CONFIG_DIR=""
RIME_DIR=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version) WANXIANG_VERSION="$2"; shift 2 ;;
    --update-model) UPDATE_MODEL=1; shift ;;
    --config-dir) CONFIG_DIR="$2"; shift 2 ;;
    --rime-dir) RIME_DIR="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--version v18.4.0] [--update-model] [--config-dir PATH] [--rime-dir PATH]"
      exit 0
      ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

OS="$(uname -s)"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KIT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

if [[ -z "$RIME_DIR" ]]; then
  if [[ "$OS" == "Darwin" ]]; then
    RIME_DIR="$HOME/Library/Rime"
  else
    RIME_DIR="$HOME/.local/share/fcitx5/rime"
  fi
fi

# 1. 检查前端是否存在
if [[ "$OS" == "Darwin" ]]; then
  if [[ ! -d "/Library/Input Methods/Squirrel.app" ]]; then
    echo "未检测到鼠须管（Squirrel）。请先安装：brew install --cask squirrel" >&2
    exit 1
  fi
elif [[ "$OS" == "Linux" ]]; then
  if ! command -v fcitx5 >/dev/null 2>&1; then
    echo "未检测到 fcitx5。请先通过包管理器安装 fcitx5 与 fcitx5-rime。" >&2
    exit 1
  fi
fi

# 2. 备份已有配置（排除 build 和 *.gram）
mkdir -p "$RIME_DIR"
if compgen -G "$RIME_DIR/*.yaml" >/dev/null; then
  BACKUP="${RIME_DIR}.backup-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$BACKUP"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --exclude='build' --exclude='*.gram' "$RIME_DIR/" "$BACKUP/"
  else
    find "$RIME_DIR" -maxdepth 1 -mindepth 1 ! -name 'build' ! -name '*.gram' -exec cp -a {} "$BACKUP/" \;
  fi
  echo "已备份到 $BACKUP"
fi

# 3. 下载并覆盖万象方案主体
WORK="$(mktemp -d "${TMPDIR:-/tmp}/rime-wanxiang-${WANXIANG_VERSION}.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
ZIP="$WORK/rime-wanxiang-base.zip"
curl -fsSL -o "$ZIP" "https://github.com/amzxyz/rime-wanxiang/releases/download/${WANXIANG_VERSION}/rime-wanxiang-base.zip"
unzip -qo "$ZIP" -d "$WORK/base"
for item in "$WORK/base"/*; do
  base_name="$(basename "$item")"
  [[ "$base_name" == "README.md" || "$base_name" == "AGENTS.md" ]] && continue
  cp -a "$item" "$RIME_DIR/"
done

# 4. 下载语法模型（约 380 MB）
GRAM="$RIME_DIR/wanxiang-lts-zh-hans.gram"
if [[ "$UPDATE_MODEL" -eq 1 || ! -f "$GRAM" ]]; then
  curl -fL -o "${GRAM}.download" "https://github.com/amzxyz/rime-wanxiang-data/releases/download/LTS/wanxiang-lts-zh-hans.gram"
  mv -f "${GRAM}.download" "$GRAM"
fi

# 5. 复制配置与扩展词库
CFG_SRC="${CONFIG_DIR:+$CONFIG_DIR/config}"
CFG_SRC="${CFG_SRC:-$KIT_ROOT/examples}"
if [[ -d "$CFG_SRC" ]]; then
  for f in "$CFG_SRC"/*.yaml; do
    [[ -f "$f" ]] || continue
    name="$(basename "$f")"
    [[ "$name" == "weasel.custom.yaml" ]] && continue
    [[ "$OS" != "Darwin" && "$name" == "squirrel.custom.yaml" ]] && continue
    cp -f "$f" "$RIME_DIR/"
  done
fi

if [[ -n "$CONFIG_DIR" ]]; then
  for sub in dicts data; do
    if [[ -d "$CONFIG_DIR/$sub" ]]; then
      for f in "$CONFIG_DIR/$sub"/*.dict.yaml; do
        [[ -f "$f" ]] || continue
        cp -f "$f" "$RIME_DIR/"
      done
    fi
  done
  if [[ -d "$CONFIG_DIR/lua" ]]; then
    mkdir -p "$RIME_DIR/lua"
    for f in "$CONFIG_DIR/lua"/*.lua; do
      [[ -f "$f" ]] || continue
      cp -f "$f" "$RIME_DIR/lua/"
    done
  fi
fi

# 6. 清理 build 并触发重新部署
rm -rf "$RIME_DIR/build"
if [[ "$OS" == "Darwin" ]]; then
  "/Library/Input Methods/Squirrel.app/Contents/MacOS/Squirrel" --reload
  echo "已触发鼠须管重新部署（$RIME_DIR）"
else
  if command -v fcitx5-remote >/dev/null 2>&1; then
    fcitx5-remote -r || true
  fi
  echo "已更新配置并触发 fcitx5-rime 重载（$RIME_DIR）"
fi
