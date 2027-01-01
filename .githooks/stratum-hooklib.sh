# stratum-hooklib.sh (S16c A4): sourced by a hook, never run. A git hook runs with GIT_DIR, GIT_INDEX_FILE and the
# other local variables of its own repository; a git call into another folder inherits them and writes this
# repository's index instead. stratum_git_in <folder> <git args...> runs git in <folder> without them.
stratum_git_in() {
  _stratum_dir=$1
  shift
  (
    unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT GIT_OBJECT_DIRECTORY \
      GIT_DIR GIT_WORK_TREE GIT_IMPLICIT_WORK_TREE GIT_GRAFT_FILE GIT_INDEX_FILE GIT_NO_REPLACE_OBJECTS \
      GIT_REPLACE_REF_BASE GIT_PREFIX GIT_SHALLOW_FILE GIT_COMMON_DIR
    git -C "$_stratum_dir" "$@"
  )
}

# stratum_has_local <commit|push>: with git alone, true when this vault may hold a local file (privacy: local): the list
# in info/exclude has an entry, or a tracked or staged note has a line that sets the value. At a push, a path that a
# local file had before counts too. git grep reads no UTF-16, so a note that is no plain text to git counts as well, and
# a line names it (SHW-T83). When git cannot answer, the answer is yes.
stratum_has_local() {
  _stratum_common=$(git rev-parse --git-common-dir) || return 0
  if [ -f "$_stratum_common/info/exclude" ]; then
    sed -n '/^# stratum: local files/,/^# stratum: end of the local files/p' "$_stratum_common/info/exclude" |
      grep -q '^/' && return 0
  fi
  if [ "$1" = push ] && [ -f "$_stratum_common/stratum-local/state.json" ]; then
    grep -q '"former": {}' "$_stratum_common/stratum-local/state.json" || return 0
  fi
  git grep --cached -q -i -E -e "^[\"']?privacy[\"']?[[:space:]]*:.*local" -- ':(icase)*.md' ':(icase)*.markdown'
  [ $? -eq 1 ] || return 0
  git grep --cached -q -i -E --all-match -e "^[\"']?privacy[\"']?[[:space:]]*:[[:space:]]*\$" \
    -e "^[[:space:]]*-[[:space:]]+[\"']?local[\"']?[[:space:]]*\$" -- ':(icase)*.md' ':(icase)*.markdown'
  [ $? -eq 1 ] || return 0
  _stratum_notes=$(git -c core.quotePath=false ls-files --eol -- ':(icase)*.md' ':(icase)*.markdown') || return 0
  _stratum_odd=$(printf '%s\n' "$_stratum_notes" | grep '^i/-text' | head -n 1 | cut -f 2-)
  [ -n "$_stratum_odd" ] || return 1
  printf '%s\n' "$_stratum_odd: git does not read this file as plain text, so its properties could not be checked." >&2
}

# stratum_privacy <commit|push> <command...> (SHW-T05): run a step of privacy_local.py and show its lines. Exit 3 is its
# own refusal. Any other nonzero exit is the step failing: a private note that goes up cannot be taken back, so the hook
# goes on only when git alone finds no local file. Returns 1 to stop the hook.
stratum_privacy() {
  _stratum_when=$1
  shift
  _stratum_out=$("$@" 2>&1)
  _stratum_rc=$?
  [ -z "$_stratum_out" ] || printf '%s\n' "$_stratum_out" >&2
  [ "$_stratum_rc" -ne 0 ] || return 0
  [ "$_stratum_rc" -ne 3 ] || return 1
  _stratum_why="$2 $3 failed (exit $_stratum_rc: $(printf '%s\n' "$_stratum_out" | tail -n 1))"
  if stratum_has_local "$_stratum_when"; then
    echo "error: $_stratum_why. This vault has, or may have, files that stay on this machine (privacy: local), so the" \
      "$_stratum_when is stopped. Give this line to your agent." >&2
    return 1
  fi
  echo "warning: $_stratum_why; the $_stratum_when goes on, because no file here is marked privacy: local." \
    "Give this line to your agent." >&2
  return 0
}

# stratum_rules <command...> (SHW-T44): run a step of git_rules.py and show its lines. Exit 3 is its refusal: returns 1 to
# stop the hook. At any other failure the hook goes on with a warning, because a broken check must not stop a save.
stratum_rules() {
  _stratum_out=$("$@" 2>&1)
  _stratum_rc=$?
  [ "$_stratum_rc" -ne 0 ] || return 0
  if [ "$_stratum_rc" -eq 3 ]; then
    printf '%s\n' "$_stratum_out" >&2
    return 1
  fi
  echo "warning: $2 $3 failed (exit $_stratum_rc: $(printf '%s\n' "$_stratum_out" | tail -n 1)); the commit goes on" \
    "without this check. Give this line to your agent." >&2
  return 0
}

# stratum_owner_value <key> (S19b T-2): the value of a `- key (hint): value` setting, read from AI-Agent/owner.local.md
# first and then from AI-Agent/owner.md, run at the repository root. The shell twin of owner_settings.py, for the hooks
# that must not start Python on every push; it reads the keys `team mode` and `github user`, whose hints hold no colon.
stratum_owner_value() {
  for _stratum_f in AI-Agent/owner.local.md AI-Agent/owner.md; do
    [ -f "$_stratum_f" ] || continue
    _stratum_v=$(sed -n -E "s/^- $1( \\([^)]*\\))?[^:]*:[[:space:]]*//p" "$_stratum_f" | head -n 1 | tr -d '\r')
    if [ -n "$_stratum_v" ]; then
      printf '%s\n' "$_stratum_v"
      return 0
    fi
  done
  return 0
}

# stratum_calls_push_check <pre-push file>: true when the hook surely calls the push step itself. The twin of
# surely_reached in privacy_local.py, with the same patterns; privacy_local-tests.py compares the two.
stratum_calls_push_check() {
  tr -d '\r' <"$1" | awk '
    { line = line $0 }
    /\\$/ { sub(/\\$/, " ", line); next }
    { now = line; line = "" }
    now ~ /^((if|while|until|for|case) |[A-Za-z_][A-Za-z0-9_]* *[(][)]|[{(])/ &&
      now !~ /[;&] *(fi|done|esac)([^A-Za-z]|$)|[})] *$/ { depth++; next }
    now ~ /^((fi|done|esac)([^A-Za-z]|$)|[})])/ { depth--; next }
    depth != 0 { next }
    now ~ /^(exit|exec)([^A-Za-z]|$)/ { exit }
    now ~ call { found = 1; exit }
    END { exit !found }
  ' call="^((printf|echo) [^|;&#]*[|] *)?(stratum_privacy [a-z]+ +)?(\"[^\"]*\"|[\$][A-Za-z_{}]+|[^ \"'|;&#]*py[^ \"'|;&#]*) +(\"[^\"|;&#]*|[^ \"'|;&#]*)privacy_local[.]py\"? +push-check( ([^|;&#]|>&)*)?[|][|] *exit +[1-9]" -
}

# stratum_guard_old_push <remote> <url> (SHW-T51): a member who edited pre-push keeps the old file at an update, and that
# file does not look for local notes. Beta.12's loads this library as its first act, so the library runs the push step
# in its place. Git's lines are read here and handed back, because the hook reads them again in team mode.
stratum_guard_old_push() {
  _stratum_lines=$(cat)
  (
    cd "$(git rev-parse --show-toplevel)" || exit 1
    VAULT=$(pwd)
    PYTHONUTF8=1
    PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
    export VAULT PYTHONUTF8 PATH
    _stratum_py=AI-Agent/vault-python
    [ ! -x .venv/Scripts/python.exe ] || _stratum_py=.venv/Scripts/python.exe
    [ ! -x .venv/bin/python ] || _stratum_py=.venv/bin/python
    printf '%s\n' "$_stratum_lines" |
      stratum_privacy push "$_stratum_py" AI-Agent/scripts/privacy_local.py push-check "$1" "$2"
  ) || exit 1
}

_stratum_hook=${ZSH_ARGZERO:-$0} # under zsh, $0 is this file
case "${_stratum_hook##*/}" in
  pre-push)
    if ! stratum_calls_push_check "$_stratum_hook"; then
      stratum_guard_old_push "$1" "$2"
      exec <<EOF
$_stratum_lines
EOF
    fi
    ;;
esac
