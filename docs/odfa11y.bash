# Generated from the odfa11y CLI parser.
_odfa11y_complete() {
  local current="${COMP_WORDS[COMP_CWORD]}" words=""
  if [ "$COMP_CWORD" -eq 1 ]; then
    words="audit plan remediate export compare run batch verify-evidence doctor config explain"
  else
    case "${COMP_WORDS[1]}" in
      audit) words="--help --schema --pdf-target --verapdf --timeout --format --strict --source-root --output --replace --quiet --width --severity --rule --limit --group" ;;
      plan) words="--help" ;;
      remediate) words="--help --plan --dry-run --replace --format" ;;
      export) words="--help --soffice --timeout --replace --format" ;;
      compare) words="--help --plan --diff-dir --soffice --timeout --format --strict --source-root --output --replace --quiet --width --severity --rule --limit --group" ;;
      run) words="--help --plan --output-dir --config --profile --warning-policy --pdf-target --quiet --wall-time --evidence-bytes --soffice --verapdf --timeout --format --private-validator-report" ;;
      batch) words="--help --output-dir --config --profile --warning-policy --pdf-target --quiet --wall-time --evidence-bytes --soffice --verapdf --timeout --format --dry-run --resume --generate-plans" ;;
      verify-evidence) words="--help --review --external-validator --format" ;;
      doctor) words="--help --soffice --timeout --verapdf --format" ;;
      config) words="--help --config --profile --warning-policy --pdf-target --quiet --wall-time --evidence-bytes --soffice --verapdf --timeout --format" ;;
      explain) words="--help --format" ;;
    esac
  fi
  COMPREPLY=()
  local word
  while IFS= read -r word; do COMPREPLY+=("$word"); done \
    < <(compgen -W "$words" -- "$current")
}
complete -o default -F _odfa11y_complete odfa11y
