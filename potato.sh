#!/usr/bin/env bash
# ================================================
#   LSPotato Blender Addon - Build Script (Linux / macOS)
#   Bản chuyển thể từ potato.bat
# ================================================

set -uo pipefail

# ---------- User Configurable Variables ----------
ADDON_NAME="LSPotato"
SOURCE_DIR="src"
DIST_DIR="dist"
DEFAULT_BLENDER_VERSION="5.2"

# ---------- Initialize paths ----------
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Thư mục cấu hình Blender (có thể override bằng biến môi trường BLENDER_BASE)
if [[ -z "${BLENDER_BASE:-}" ]]; then
    case "$(uname -s)" in
        Darwin) BLENDER_BASE="$HOME/Library/Application Support/Blender" ;;
        *)      BLENDER_BASE="${XDG_CONFIG_HOME:-$HOME/.config}/blender" ;;
    esac
fi

# Python dùng để chạy package.py
if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
else
    PYTHON_BIN="python"
fi

# ---------- Get current Git branch ----------
GIT_BRANCH="unknown"
if _branch="$(git -C "$ROOT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null)"; then
    GIT_BRANCH="$_branch"
fi
# Tên branch có thể chứa "/" (vd: feature/x) -> đổi thành "_" để dùng làm tên file
BRANCH_SLUG="${GIT_BRANCH//\//_}"

# ---------- Parse command-line arguments ----------
OPERATION="${1:-help}"
[[ $# -gt 0 ]] && shift

AUTO_RELOAD=0
BLENDER_VERSION=""
# Chấp nhận --auto và blender version theo thứ tự bất kỳ
for arg in "$@"; do
    case "$arg" in
        --auto|--AUTO) AUTO_RELOAD=1 ;;
        *)             BLENDER_VERSION="$arg" ;;
    esac
done
BLENDER_VERSION="${BLENDER_VERSION:-$DEFAULT_BLENDER_VERSION}"

# ---------- Calculate full paths ----------
FULL_SOURCE="$ROOT_DIR/$SOURCE_DIR"
FULL_DIST="$ROOT_DIR/$DIST_DIR"
ADDON_INSTALL_DIR="$BLENDER_BASE/$BLENDER_VERSION/extensions/user_default"

# ---------- Logging helpers ----------
log_info()    { echo "[INFO] $*"; }
log_error()   { echo "[ERROR] $*" >&2; }
log_success() { echo "[SUCCESS] $*"; }

# ================================================
# Help documentation
# ================================================
show_help() {
    cat <<EOF

================================================
  LSPotato Blender Addon - Build Script
================================================
  Location : $ROOT_DIR
  Branch   : $GIT_BRANCH
================================================

USAGE:
  ./potato.sh <command> [blender_version] [--auto]

COMMANDS:

  package                Build zip into dist/LSPotato_<branch>.zip
                         Runs cleanup + clean first, then zips src/

  install [version]      Package then copy src/ into Blender extensions dir
                         (extensions/user_default/LSPotato). Verifies the
                         target Blender version is installed first

  uninstall [version]    Remove the extension folder from Blender extensions dir

  clean                  Delete dist/ and all *.pyc + __pycache__ artifacts

  test                   Run flake8 lint checks on src/ (requires flake8)
                         Exit code 1 on any lint error

  dev                    Package and install (alias for: ./potato.sh install)

  reload [version]       Uninstall then re-install
                         Faster re-deploy when Blender is already closed

  reload [version] --auto
                         Reload once, then watch src/ for file changes and
                         reload automatically on every save
                         Press Ctrl+C to stop watching
                         (dùng inotifywait nếu có, nếu không sẽ polling)

ARGUMENTS:

  [version]              Target Blender version (default: $DEFAULT_BLENDER_VERSION)
                         Must match an installed Blender data folder

  --auto                 Enable file-watch auto-reload (only valid with reload)
                         Can appear before or after [version]:
                           ./potato.sh reload --auto
                           ./potato.sh reload --auto 5.1
                           ./potato.sh reload 5.1 --auto

BLENDER PATH:
  Base  : $BLENDER_BASE
  Target: $ADDON_INSTALL_DIR/$ADDON_NAME
  (override base bằng: BLENDER_BASE=/path/to/blender ./potato.sh install)

EXAMPLES:
  ./potato.sh package
  ./potato.sh install
  ./potato.sh install 4.2
  ./potato.sh uninstall 5.1
  ./potato.sh reload
  ./potato.sh reload --auto
  ./potato.sh reload --auto 4.2
  ./potato.sh test
  ./potato.sh clean
================================================
EOF
}

# ================================================
# Clean build artifacts
# ================================================
do_clean() {
    echo
    log_info "Cleaning build artifacts..."
    rm -rf "$FULL_DIST"
    find "$FULL_SOURCE" -type f -name '*.pyc' -delete 2>/dev/null
    find "$FULL_SOURCE" -type d -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null
    log_success "Clean done."
}

# ================================================
# Remove stale generated node files from source
# ================================================
cleanup_stale_nodes() {
    local ramp_file="$FULL_SOURCE/nodes/shader/lscherry/build_face_ramp.py"
    local init_file="$FULL_SOURCE/nodes/shader/lscherry/__init__.py"

    if [[ -f "$ramp_file" ]]; then
        rm -f "$ramp_file"
        log_info "Removed stale: nodes/shader/lscherry/build_face_ramp.py"
    fi

    if [[ -f "$init_file" ]]; then
        # -i.bak chạy được trên cả GNU sed và BSD sed
        sed -i.bak '/from \.build_face_ramp import/d' "$init_file" && rm -f "$init_file.bak"
    fi
}

# ================================================
# Build addon zip package
# ================================================
do_package() {
    cleanup_stale_nodes
    do_clean
    echo
    log_info "Packaging addon [$GIT_BRANCH]..."
    mkdir -p "$FULL_DIST"

    # Tạo zip tại: dist/LSPotato_<branch>.zip
    ZIP_PATH="$FULL_DIST/${ADDON_NAME}_${BRANCH_SLUG}.zip"

    (cd "$ROOT_DIR" && "$PYTHON_BIN" package.py "$FULL_SOURCE" "$ZIP_PATH")

    if [[ ! -f "$ZIP_PATH" ]]; then
        log_error "Failed to create zip package"
        return 1
    fi
    log_info "Created: $ZIP_PATH"
}

# ================================================
# Install to Blender
# ================================================
do_install() {
    do_package || return 1
    echo
    log_info "Installing [$GIT_BRANCH] as a Blender $BLENDER_VERSION extension..."

    # Verify the target Blender version is installed
    if [[ ! -d "$BLENDER_BASE/$BLENDER_VERSION" ]]; then
        log_error "Blender $BLENDER_VERSION not found at: \"$BLENDER_BASE/$BLENDER_VERSION\""
        log_error "Please verify Blender version and installation"
        return 1
    fi

    # Install as a local extension under the "user_default" repository.
    local target="$ADDON_INSTALL_DIR/$ADDON_NAME"
    mkdir -p "$target"
    cp -a "$FULL_SOURCE"/. "$target"/

    log_info "Installed to: \"$target\""
    log_info "Branch: $GIT_BRANCH"
    log_info "Restart Blender, then enable \"LSPotato\" in Preferences > Add-ons."
    log_info "For a fully faithful test use Blender's \"Install from Disk\" on the"
    log_info "dist zip, or run: blender --command extension validate"
}

# ================================================
# Remove from Blender
# ================================================
do_uninstall() {
    echo
    log_info "Uninstalling from Blender $BLENDER_VERSION..."
    local addon_path="$ADDON_INSTALL_DIR/$ADDON_NAME"

    if [[ -e "$addon_path" ]]; then
        rm -rf "$addon_path"
        log_info "Removed: \"$addon_path\""
    else
        log_error "Addon not found: \"$addon_path\""
    fi
}

# ================================================
# Run code checks
# ================================================
do_test() {
    echo
    log_info "Running code checks (flake8)..."
    if flake8 "$FULL_SOURCE"; then
        log_success "All tests passed!"
    else
        log_error "Code checks failed"
        return 1
    fi
}

# ================================================
# Development shortcut (alias for install)
# ================================================
do_dev() {
    do_install || return 1
    echo
    log_success "Install complete for [$GIT_BRANCH]!"
}

# ================================================
# Uninstall then re-install
# ================================================
do_reload() {
    do_uninstall
    do_install || return 1
    echo
    log_success "Reload complete for [$GIT_BRANCH]!"
    echo "!! Happy Cherrying !!"
    echo
}

# ================================================
# Auto-reload helpers
# ================================================
# Chụp "dấu vân tay" của src/ (bỏ qua .pyc và __pycache__) để phát hiện thay đổi
_snapshot() {
    find "$FULL_SOURCE" -type f ! -name '*.pyc' ! -path '*/__pycache__/*' \
        -printf '%p %T@ %s\n' 2>/dev/null | sort | sha1sum
}

# Chặn cho tới khi có file thay đổi trong src/
_wait_for_change() {
    if command -v inotifywait >/dev/null 2>&1; then
        if inotifywait -r -q \
            -e modify,create,delete,move \
            --exclude '(__pycache__|\.pyc$)' \
            "$FULL_SOURCE" >/dev/null 2>&1; then
            return 0
        fi
    fi

    # Fallback: polling mỗi giây
    local before after
    before="$(_snapshot)"
    while true; do
        sleep 1
        after="$(_snapshot)"
        [[ "$after" != "$before" ]] && return 0
    done
}

# ================================================
# Auto-reload: watch src/ and reload on every change
# ================================================
do_reload_auto() {
    echo
    log_info "Auto-reload mode [$GIT_BRANCH] | Blender $BLENDER_VERSION"
    log_info "Watching: $FULL_SOURCE"
    log_info "Press Ctrl+C to stop."

    trap 'echo; log_info "Stopped watching."; exit 0' INT TERM

    while true; do
        do_reload
        echo
        log_info "Watching for changes..."
        _wait_for_change
        echo "[WATCH] Change detected, waiting for writes to settle..."
        sleep 1
    done
}

# ================================================
# Main command router
# ================================================
if [[ "$OPERATION" != "help" && ! -d "$FULL_SOURCE" ]]; then
    log_error "Source directory not found at $FULL_SOURCE"
    exit 1
fi

case "$OPERATION" in
    reload)
        if [[ "$AUTO_RELOAD" == "1" ]]; then
            do_reload_auto
        else
            do_reload
        fi
        ;;
    package)   do_package ;;
    install)   do_install ;;
    uninstall) do_uninstall ;;
    clean)     do_clean ;;
    test)      do_test ;;
    dev)       do_dev ;;
    help|*)    show_help ;;
esac
exit $?
