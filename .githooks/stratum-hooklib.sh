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
