# Generated from the odfa11y CLI parser.
_odfa11y_complete() {
  local current="${COMP_WORDS[COMP_CWORD]}" words="" scope="" token word
  local index
  COMPREPLY=()
  for ((index=1; index<COMP_CWORD; index++)); do
    token="${COMP_WORDS[index]}"
    [ "$token" = "--" ] && return
    [ "$index" = 1 ] && [ "$token" = "--json" ] && continue
    case "$scope:$token" in
      ":audit") scope="audit" ;;
      ":plan") scope="plan" ;;
      ":remediate") scope="remediate" ;;
      ":export") scope="export" ;;
      ":compare") scope="compare" ;;
      ":run") scope="run" ;;
      ":batch") scope="batch" ;;
      ":evidence") scope="evidence" ;;
      ":example") scope="example" ;;
      ":doctor") scope="doctor" ;;
      ":config") scope="config" ;;
      ":explain") scope="explain" ;;
      "plan:create") scope="plan create" ;;
      "plan:check") scope="plan check" ;;
      "plan:diff") scope="plan diff" ;;
      "plan:format") scope="plan format" ;;
      "evidence:verify") scope="evidence verify" ;;
      "evidence:prepare-review") scope="evidence prepare-review" ;;
      "evidence:finalize-review") scope="evidence finalize-review" ;;
      "evidence:prepare-attachment") scope="evidence prepare-attachment" ;;
      "example:copy") scope="example copy" ;;
      "config:show") scope="config show" ;;
      "plan:"*) return ;;
      "evidence:"*) return ;;
      "example:"*) return ;;
      "config:"*) return ;;
      :*) return ;;
    esac
  done
  case "$scope" in
    "") words="audit plan remediate export compare run batch evidence example doctor config explain -h --help --version" ;;
    "audit") words="-h --help --version --schema --pdf-target --verapdf --timeout --strict --source-root --sarif --details --replace --quiet --width --severity --rule --limit --group" ;;
    "plan") words="create check diff format -h --help --version" ;;
    "plan create") words="-h --help --version --output --replace --all" ;;
    "plan check") words="-h --help --version" ;;
    "plan diff") words="-h --help --version" ;;
    "plan format") words="-h --help --version --output --replace" ;;
    "remediate") words="-h --help --version --plan --dry-run --replace" ;;
    "export") words="-h --help --version --soffice --timeout --replace" ;;
    "compare") words="-h --help --version --plan --diff-dir --soffice --timeout --strict --source-root --sarif --details --replace --quiet --width --severity --rule --limit --group" ;;
    "run") words="-h --help --version --plan --output-dir --config --profile --warning-policy --pdf-target --quiet --wall-time --evidence-bytes --soffice --verapdf --timeout --private-validator-report" ;;
    "batch") words="-h --help --version --output-dir --config --profile --warning-policy --pdf-target --quiet --wall-time --evidence-bytes --soffice --verapdf --timeout --dry-run --resume --generate-plans" ;;
    "evidence") words="verify prepare-review finalize-review prepare-attachment -h --help --version" ;;
    "evidence verify") words="-h --help --version --review --external-validator" ;;
    "evidence prepare-review") words="-h --help --version --output" ;;
    "evidence finalize-review") words="-h --help --version --output" ;;
    "evidence prepare-attachment") words="-h --help --version --tool --scope --privacy --output" ;;
    "example") words="copy -h --help --version" ;;
    "example copy") words="-h --help --version" ;;
    "doctor") words="-h --help --version --soffice --timeout --verapdf" ;;
    "config") words="show -h --help --version" ;;
    "config show") words="-h --help --version --config --profile --warning-policy --pdf-target --quiet --wall-time --evidence-bytes --soffice --verapdf --timeout" ;;
    "explain") words="-h --help --version" ;;
  esac
  [ "$COMP_CWORD" = 1 ] && words="$words --json"
  while IFS= read -r word; do COMPREPLY+=("$word"); done < <(compgen -W "$words" -- "$current")
}
complete -o default -F _odfa11y_complete odfa11y
