# term_rc.sh — profil du shell ouvert depuis le moniteur (utilisé par term_bridge.py : bash --rcfile).
# Charge les profils habituels du compte, puis envoie chaque ligne exécutée au journal (identifiant « site-term-cmd »),
# avec le pseudo du site de la personne (SITE_WEB_USER) : le moniteur sait ainsi qui a tapé quoi.
# C'est un journal de confort, pas une barrière : le shell appartient à l'utilisateur du compte.
[ -f /etc/bash.bashrc ] && . /etc/bash.bashrc
[ -f "$HOME/.bashrc" ] && . "$HOME/.bashrc"

HISTCONTROL=
HISTIGNORE=
__site_cmd_n=""

__site_cmdlog() {
  local rc=$? n cmd                       # $? est rendu intact pour le prompt (✘ code)
  __site_cmdlog_run
  return $rc
}
__site_cmdlog_run() {
  local n cmd
  read -r n cmd <<< "$(HISTTIMEFORMAT= builtin history 1)"
  [ -n "$cmd" ] || return 0
  [ "$n" = "$__site_cmd_n" ] && return 0
  __site_cmd_n="$n"
  logger -t site-term-cmd -p local5.info -- "webid=${SITE_WEB_ID:-0} web=${SITE_WEB_USER:-?} unix=${USER} cmd=${cmd}"
}
PROMPT_COMMAND=(__site_cmdlog "${PROMPT_COMMAND[@]}")
