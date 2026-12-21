#!/usr/bin/env bash
# Create the read-only service account the agent uses for BigQuery, and let your own login impersonate it
# (request short-lived tokens for it), so no key file is ever made. Safe to rerun.
#
# Run after `uv run cnm load-bq --project PROJECT` has created the dataset:
#   scripts/bq_reader_setup.sh PROJECT [DATASET]
#
# Grants, and nothing else:
#   BigQuery Job User on the project      (run query jobs)
#   BigQuery Data Viewer on DATASET only  (read its tables and views)
#   Service Account Token Creator for your own login, on this one account
# Undo: gcloud iam service-accounts delete cnm-agent-reader@PROJECT.iam.gserviceaccount.com --project PROJECT
set -euo pipefail

PROJECT="${1:?usage: scripts/bq_reader_setup.sh PROJECT [DATASET]}"
DATASET="${2:-cnm}"
LOCATION="${CNM_BQ_LOCATION:-US}"
NAME="cnm-agent-reader"
SA="${NAME}@${PROJECT}.iam.gserviceaccount.com"
export PATH="$HOME/google-cloud-sdk/bin:$PATH"  # the user-level Google Cloud CLI, if it is not on PATH

ME="$(gcloud config get-value account 2>/dev/null)"
[ -n "$ME" ] || { echo "No gcloud login; run: gcloud auth login" >&2; exit 1; }

echo "1/5 Enabling the IAM and IAM Credentials APIs"
gcloud services enable iam.googleapis.com iamcredentials.googleapis.com --project "$PROJECT"

echo "2/5 Service account $NAME"
if ! gcloud iam service-accounts describe "$SA" --project "$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$NAME" --project "$PROJECT" \
    --display-name "CNM agent (read-only BigQuery)"
fi

echo "3/5 BigQuery Job User on project $PROJECT"
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA" \
  --role roles/bigquery.jobUser --condition None --quiet >/dev/null

echo "4/5 BigQuery Data Viewer on dataset $DATASET only"
bq query --project_id "$PROJECT" --location "$LOCATION" --use_legacy_sql=false --quiet \
  "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`$PROJECT.$DATASET\` TO \"serviceAccount:$SA\""

echo "5/5 Letting your login impersonate $NAME"
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$PROJECT" \
  --member "user:$ME" --role roles/iam.serviceAccountTokenCreator --quiet >/dev/null

cat <<EOF
Done. Permissions can take a few minutes to apply. Then:
  export CNM_BQ_PROJECT=$PROJECT CNM_BQ_SERVICE_ACCOUNT=$SA
  uv run pytest -m bigquery tests/test_agent_bigquery_live.py
EOF
