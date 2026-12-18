#!/bin/sh
set -eu
REPO_PATH=$(pwd)
SITE_PATH=$(mktemp -d)
trap 'rm -rf "$SITE_PATH"' EXIT
DEMO_URL="https://github.com/$DEMO_REPO.git"
cd "$SITE_PATH"
git clone -q "$DEMO_URL" "$SITE_PATH"
git config --local user.name  "site-publisher"
git config --local user.email "site-publisher@example.invalid"
git rm -r -q .
cp -r "$REPO_PATH/site/." "$SITE_PATH"
git add .
if git diff --quiet --cached; then
    echo "No changes, nothing to publish"
    exit 0
fi
git commit -q -m "Publish site"
git -c credential.helper='!f() { test "$1" = get && echo "username=x-access-token" && echo "password=$GH_TOKEN"; }; f' push -q "$DEMO_URL" main