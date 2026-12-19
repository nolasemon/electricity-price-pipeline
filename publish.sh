#!/bin/sh
set -eu
REPO_PATH=$(pwd)
SITE_PATH=$(mktemp -d)
CMP_PATH=$(mktemp -d)
trap 'rm -rf "$SITE_PATH" "$CMP_PATH"' EXIT
DEMO_URL="https://github.com/$DEMO_REPO.git"
cd "$SITE_PATH"
git clone -q "$DEMO_URL" "$SITE_PATH"
git config --local user.name  "site-publisher"
git config --local user.email "site-publisher@example.invalid"
if [ -f data.json ]; then
    jq 'del(.generated_at)' data.json > "$CMP_PATH/raw_data_old.json"
fi
git rm -r -q .
cp -R "$REPO_PATH/site/." "$SITE_PATH"
if [ -f data.json ]; then
    jq 'del(.generated_at)' data.json > "$CMP_PATH/raw_data.json"
fi
git add .
if [ -f "$CMP_PATH/raw_data_old.json" ] && [ -f "$CMP_PATH/raw_data.json" ] \
    && cmp -s "$CMP_PATH/raw_data_old.json" "$CMP_PATH/raw_data.json" \
    && git diff --quiet --cached -- index.html; then
    echo "No changes, nothing to publish"
    exit 0
fi
git commit -q -m "Publish site"
git -c credential.helper='!f() { test "$1" = get && echo "username=x-access-token" && echo "password=$GH_TOKEN"; }; f' push -q "$DEMO_URL" main