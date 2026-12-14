#!/usr/bin/env bash
# Identité de signature locale pour Nova Studio et Nova.app sur Mac, sans compte Apple :
#   ./scripts/mac_signing_identity.sh           la crée si elle manque (certificat autosigné « Nova Studio (local) »
#                                               dans le trousseau de session), puis vérifie que codesign s'en sert
#   ./scripts/mac_signing_identity.sh --check   dit seulement si elle est là et utilisable
#   ./scripts/mac_signing_identity.sh --hash    pour build_native.sh et install_mac.sh : empreinte SHA-1 de l'identité
#                                               à utiliser (NOVA_MAC_SIGN_IDENTITY, nom ou empreinte, sinon
#                                               « Nova Studio (local) ») ; code 1 si absente (signature ad hoc),
#                                               2 si présente mais inutilisable (ou NOVA_MAC_SIGN_IDENTITY introuvable)
# Une signature ad hoc change à chaque construction, et macOS lie l'accès au micro à la signature : il le redemande.
# Signée par une même identité, l'appli garde la même exigence désignée (identifiant + certificat) d'une construction
# à l'autre. Inutile de faire approuver le certificat : codesign signe avec un certificat autosigné non approuvé.
# NOVA_MAC_KEYCHAIN (essais) : trousseau à utiliser à la place de celui de session.
set -uo pipefail

NAME="Nova Studio (local)"
KEYCHAIN="${NOVA_MAC_KEYCHAIN:-}"

say() { printf '%s\n' "$*" >&2; }

identity_hash() {  # $1 = nom ou empreinte : empreinte SHA-1 de la première identité de signature de code qui correspond
  local want
  want="$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"
  # Toutes les identités, approuvées ou non (« -v » écarterait le certificat autosigné).
  security find-identity -p codesigning ${KEYCHAIN:+"$KEYCHAIN"} 2>/dev/null | awk -F'"' -v name="$1" -v hash="$want" '
    { split($1, f, " ")
      if (length(f[2]) == 40 && f[2] ~ /^[0-9A-F]+$/ && (f[2] == hash || $2 == name)) { print f[2]; exit } }'
}

test_sign() {  # $1 = empreinte, $2 = « attendre » : codesign signe une copie de /usr/bin/true ?
  local dir pid rc i=0
  dir="$(mktemp -d)" || return 1
  cp /usr/bin/true "$dir/essai" || { rm -rf "$dir"; return 1; }
  if [[ "${2:-}" == attendre ]]; then
    # Au premier plan : macOS peut demander l'accès à la clé (mot de passe de session, « Toujours autoriser »).
    codesign --force --sign "$1" ${KEYCHAIN:+--keychain "$KEYCHAIN"} "$dir/essai" >/dev/null
    rc=$?
  else
    codesign --force --sign "$1" ${KEYCHAIN:+--keychain "$KEYCHAIN"} "$dir/essai" >/dev/null 2>&1 &
    pid=$!
    # Une fenêtre « codesign veut utiliser la clé » bloquerait une construction en arrière-plan : 20 s au plus.
    while kill -0 "$pid" 2>/dev/null && [[ $i -lt 40 ]]; do sleep 0.5; i=$((i + 1)); done
    kill "$pid" 2>/dev/null
    wait "$pid"
    rc=$?
  fi
  rm -rf "$dir"
  return "$rc"
}

resolve() {  # HASH = identité à utiliser ; 0 utilisable, 1 absente, 2 présente mais inutilisable
  HASH="$(identity_hash "${NOVA_MAC_SIGN_IDENTITY:-$NAME}")"
  if [[ -z "$HASH" ]]; then
    # Demandée explicitement : pas de repli silencieux sur la signature ad hoc.
    [[ -n "${NOVA_MAC_SIGN_IDENTITY:-}" ]] && return 2
    return 1
  fi
  test_sign "$HASH" || return 2
}

create() {  # certificat autosigné de signature de code et sa clé, importés dans le trousseau $1
  local dir pass
  dir="$(mktemp -d)" || return 1
  chmod 700 "$dir"
  cat > "$dir/cert.cnf" <<EOF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
subjectKeyIdentifier = hash
EOF
  pass="$(/usr/bin/openssl rand -hex 16)"
  # /usr/bin/openssl (LibreSSL de macOS) : le PKCS#12 d'OpenSSL 3 (Homebrew) est illisible pour « security import ».
  # 7300 jours : 20 ans, la signature reste la même jusque-là.
  if /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 7300 -config "$dir/cert.cnf" \
      -keyout "$dir/key.pem" -out "$dir/cert.pem" 2>/dev/null &&
    NOVA_P12_PASS="$pass" /usr/bin/openssl pkcs12 -export -inkey "$dir/key.pem" -in "$dir/cert.pem" -name "$NAME" \
      -passout env:NOVA_P12_PASS -out "$dir/id.p12" &&
    security import "$dir/id.p12" -k "$1" -f pkcs12 -P "$pass" -T /usr/bin/codesign >/dev/null; then
    rm -rf "$dir"
    return 0
  fi
  rm -rf "$dir"
  return 1
}

[[ "$(uname -s)" == Darwin ]] || { say "Signature des applis Mac : seulement sur macOS."; exit 1; }

case "${1:-}" in
  --hash)
    resolve
    rc=$?
    [[ $rc -eq 0 ]] && printf '%s\n' "$HASH"
    exit "$rc"
    ;;
  --check)
    want="${NOVA_MAC_SIGN_IDENTITY:-$NAME}"
    resolve
    rc=$?
    case $rc in
      0) say "Identité « $want » présente et utilisable (SHA-1 $HASH) : Nova Studio et Nova.app sont signées avec." ;;
      1) say "Identité « $want » absente : Nova Studio et Nova.app sont signées ad hoc (créer l'identité :" \
           "./scripts/mac_signing_identity.sh)." ;;
      *) if [[ -z "$HASH" ]]; then
           say "Identité « $want » (NOVA_MAC_SIGN_IDENTITY) introuvable dans les trousseaux."
         else
           say "Identité « $want » présente, mais codesign ne peut pas s'en servir sans confirmation :" \
             "relance ./scripts/mac_signing_identity.sh."
         fi ;;
    esac
    exit "$rc"
    ;;
  "") ;;
  *) say "Usage : $0 [--check|--hash]"; exit 2 ;;
esac

[[ -n "${NOVA_MAC_SIGN_IDENTITY:-}" ]] &&
  say "Note : NOVA_MAC_SIGN_IDENTITY est posée, les constructions signent avec « $NOVA_MAC_SIGN_IDENTITY »."
HASH="$(identity_hash "$NAME")"
if [[ -n "$HASH" ]] && test_sign "$HASH"; then
  say "Identité « $NAME » déjà prête (SHA-1 $HASH)."
  exit 0
fi
kc="${KEYCHAIN:-$(security login-keychain -d user | sed -e 's/^ *"//' -e 's/"$//')}"
if [[ -z "$HASH" ]]; then
  say "Création de l'identité « $NAME » dans $kc…"
  create "$kc" || { say "Création impossible."; exit 1; }
  HASH="$(identity_hash "$NAME")"
  [[ -n "$HASH" ]] || { say "Identité importée mais introuvable dans le trousseau."; exit 1; }
fi
# Importée avec l'accès de /usr/bin/codesign, la clé sert sans rien demander. Sinon (autre version de macOS, clé
# importée autrement), une signature au premier plan laisse macOS demander l'accès une fois pour toutes.
if ! test_sign "$HASH"; then
  say "macOS va demander le mot de passe de ta session pour codesign : choisis « Toujours autoriser »."
  if ! { test_sign "$HASH" attendre && test_sign "$HASH"; }; then
    say "codesign ne peut pas signer avec « $NAME » sans confirmation : relance le script."
    exit 1
  fi
fi
say "Identité « $NAME » prête (SHA-1 $HASH)."
say "La prochaine construction de Nova Studio la prend : Réglages > Nova Studio > « Reconstruire Nova Studio »"
say "(ou ./scripts/build_native.sh), et ./scripts/install_mac.sh --app-only pour Nova.app. macOS redemande"
say "l'accès au micro une dernière fois, puis s'en souvient d'une mise à jour à l'autre."
