# Generated from the odfa11y CLI bindings.
_odfa11y_complete() {
  local current="${COMP_WORDS[COMP_CWORD]}" words="" scope="" token word
  local index root_terminated=0 pending=0
  COMPREPLY=()
  for ((index=1; index<COMP_CWORD; index++)); do
    token="${COMP_WORDS[index]}"
    if ((pending)); then ((pending--)); continue; fi
    [ "$index" = 1 ] && [ "$token" = "--json" ] && continue
    if [ "$token" = "--" ]; then
      if [ -z "$scope" ] && ((!root_terminated)); then
        root_terminated=1
        continue
      fi
      return
    fi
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
      "audit:--pdf-target") pending=1 ;;
      "audit:--verapdf") pending=1 ;;
      "audit:--timeout") pending=1 ;;
      "audit:--source-root") pending=1 ;;
      "audit:--sarif") pending=1 ;;
      "audit:--width") pending=1 ;;
      "audit:--severity") pending=1 ;;
      "audit:--rule") pending=1 ;;
      "audit:--limit") pending=1 ;;
      "audit:--group") pending=1 ;;
      "plan:create") scope="plan create" ;;
      "plan:check") scope="plan check" ;;
      "plan:diff") scope="plan diff" ;;
      "plan:format") scope="plan format" ;;
      "plan create:--output") pending=1 ;;
      "plan format:--output") pending=1 ;;
      "remediate:preview") scope="remediate preview" ;;
      "remediate:publish") scope="remediate publish" ;;
      "remediate preview:--plan") pending=1 ;;
      "remediate publish:--plan") pending=1 ;;
      "remediate publish:--output") pending=1 ;;
      "export:--soffice") pending=1 ;;
      "export:--timeout") pending=1 ;;
      "compare:--plan") pending=1 ;;
      "compare:--diff-dir") pending=1 ;;
      "compare:--soffice") pending=1 ;;
      "compare:--timeout") pending=1 ;;
      "compare:--source-root") pending=1 ;;
      "compare:--sarif") pending=1 ;;
      "compare:--width") pending=1 ;;
      "compare:--severity") pending=1 ;;
      "compare:--rule") pending=1 ;;
      "compare:--limit") pending=1 ;;
      "compare:--group") pending=1 ;;
      "run:--plan") pending=1 ;;
      "run:--output-dir") pending=1 ;;
      "run:--config") pending=1 ;;
      "run:--profile") pending=1 ;;
      "run:--pdf-target") pending=1 ;;
      "run:--warning-policy") pending=1 ;;
      "run:--timeout") pending=1 ;;
      "run:--soffice") pending=1 ;;
      "run:--verapdf") pending=1 ;;
      "run:--wall-time") pending=1 ;;
      "run:--evidence-bytes") pending=1 ;;
      "run:--private-validator-report") pending=1 ;;
      "batch:run") scope="batch run" ;;
      "batch:preview") scope="batch preview" ;;
      "batch:generate-plans") scope="batch generate-plans" ;;
      "batch run:--output-dir") pending=1 ;;
      "batch run:--config") pending=1 ;;
      "batch run:--profile") pending=1 ;;
      "batch run:--pdf-target") pending=1 ;;
      "batch run:--warning-policy") pending=1 ;;
      "batch run:--timeout") pending=1 ;;
      "batch run:--soffice") pending=1 ;;
      "batch run:--verapdf") pending=1 ;;
      "batch run:--wall-time") pending=1 ;;
      "batch run:--evidence-bytes") pending=1 ;;
      "batch generate-plans:--output-dir") pending=1 ;;
      "evidence:verify") scope="evidence verify" ;;
      "evidence:prepare-review") scope="evidence prepare-review" ;;
      "evidence:finalize-review") scope="evidence finalize-review" ;;
      "evidence:prepare-attachment") scope="evidence prepare-attachment" ;;
      "evidence verify:--review") pending=1 ;;
      "evidence verify:--external-validator") pending=2 ;;
      "evidence prepare-review:--output") pending=1 ;;
      "evidence finalize-review:--output") pending=1 ;;
      "evidence prepare-attachment:--tool") pending=1 ;;
      "evidence prepare-attachment:--scope") pending=1 ;;
      "evidence prepare-attachment:--privacy") pending=1 ;;
      "evidence prepare-attachment:--output") pending=1 ;;
      "example:copy") scope="example copy" ;;
      "doctor:--soffice") pending=1 ;;
      "doctor:--timeout") pending=1 ;;
      "doctor:--verapdf") pending=1 ;;
      "config:show") scope="config show" ;;
      "config show:--config") pending=1 ;;
      "config show:--profile") pending=1 ;;
      "config show:--pdf-target") pending=1 ;;
      "config show:--warning-policy") pending=1 ;;
      "config show:--timeout") pending=1 ;;
      "config show:--soffice") pending=1 ;;
      "config show:--verapdf") pending=1 ;;
      "config show:--wall-time") pending=1 ;;
      "config show:--evidence-bytes") pending=1 ;;
      "plan:"*) return ;;
      "remediate:"*) return ;;
      "batch:"*) return ;;
      "evidence:"*) return ;;
      "example:"*) return ;;
      "config:"*) return ;;
      :*) return ;;
    esac
  done
  ((pending)) && return
  case "$scope" in
    "")
      if ((root_terminated)); then words="audit plan remediate export compare run batch evidence example doctor config explain"
      else words="audit plan remediate export compare run batch evidence example doctor config explain -h --help --version"; fi ;;
    "audit") words="-h --help --version --schema --pdf-target --verapdf --timeout --strict --source-root --sarif --details --replace --quiet --width --severity --rule --limit --group" ;;
    "plan") words="create check diff format -h --help --version" ;;
    "plan create") words="-h --help --version --output --replace --all" ;;
    "plan check") words="-h --help --version" ;;
    "plan diff") words="-h --help --version" ;;
    "plan format") words="-h --help --version --output --replace" ;;
    "remediate") words="preview publish -h --help --version" ;;
    "remediate preview") words="-h --help --version --plan" ;;
    "remediate publish") words="-h --help --version --plan --output --replace" ;;
    "export") words="-h --help --version --soffice --timeout --replace" ;;
    "compare") words="-h --help --version --plan --diff-dir --soffice --timeout --strict --source-root --sarif --details --replace --quiet --width --severity --rule --limit --group" ;;
    "run") words="-h --help --version --plan --output-dir --config --profile --pdf-target --warning-policy --timeout --soffice --verapdf --wall-time --evidence-bytes --quiet --private-validator-report" ;;
    "batch") words="run preview generate-plans -h --help --version" ;;
    "batch run") words="-h --help --version --output-dir --config --profile --pdf-target --warning-policy --timeout --soffice --verapdf --wall-time --evidence-bytes --quiet --resume" ;;
    "batch preview") words="-h --help --version" ;;
    "batch generate-plans") words="-h --help --version --output-dir" ;;
    "evidence") words="verify prepare-review finalize-review prepare-attachment -h --help --version" ;;
    "evidence verify") words="-h --help --version --review --external-validator" ;;
    "evidence prepare-review") words="-h --help --version --output" ;;
    "evidence finalize-review") words="-h --help --version --output" ;;
    "evidence prepare-attachment") words="-h --help --version --tool --scope --privacy --output" ;;
    "example") words="copy -h --help --version" ;;
    "example copy") words="-h --help --version" ;;
    "doctor") words="-h --help --version --soffice --timeout --verapdf" ;;
    "config") words="show -h --help --version" ;;
    "config show") words="-h --help --version --config --profile --pdf-target --warning-policy --timeout --soffice --verapdf --wall-time --evidence-bytes" ;;
    "explain") words="-h --help --version" ;;
  esac
  [ "$COMP_CWORD" = 1 ] && words="$words --json"
  while IFS= read -r word; do COMPREPLY+=("$word"); done < <(compgen -W "$words" -- "$current")
}
complete -o default -F _odfa11y_complete odfa11y
