#!/usr/bin/env bash
# Uso: clean-branches.sh local|remote [--dry]
# Só remove branches já mergeadas em origin/<base>; nunca as protegidas, a atual
# nem as ocupadas por outro worktree. Local usa `git branch -d` (recusa não-mergeadas).
set -u
mode=${1:-}; dry=${2:-}
git rev-parse --git-dir >/dev/null 2>&1 || { echo "Não é um repositório git."; exit 1; }
git fetch --prune -q 2>&1
base=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | sed 's#^origin/##'); base=${base:-main}
git rev-parse --verify -q "origin/$base" >/dev/null || { echo "origin/$base não existe."; exit 1; }
protected="^(main|master|develop|developer|release/.*|$base)$"

case "$mode" in
  local)
    mapfile -t list < <(git for-each-ref refs/heads --merged "origin/$base" --format='%(refname:short)|%(worktreepath)' \
      | awk -F'|' '$2==""{print $1}' | grep -Ev "$protected")
    where="local" ;;
  remote)
    mapfile -t list < <(git for-each-ref refs/remotes/origin --merged "origin/$base" --format='%(refname:strip=3)' \
      | grep -Ev "^HEAD$" | grep -Ev "$protected")
    where="remota (origin)" ;;
  *) echo "Uso: clean-branches.sh local|remote [--dry]"; exit 2 ;;
esac

[ ${#list[@]} -eq 0 ] && { echo "Nenhuma branch $where mergeada em origin/$base para limpar."; exit 0; }
for b in "${list[@]}"; do
  if [ -n "$dry" ]; then echo "apagaria: $b"
  elif [ "$mode" = local ]; then git branch -d "$b"
  else git push origin --delete "$b" 2>&1 | tail -1; fi
done
[ -n "$dry" ] && echo "(simulação: nada foi apagado)"
exit 0
