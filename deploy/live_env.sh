#!/bin/sh
# Adds the live site's own settings to .env. Run it once on the server:
#   sh deploy/live_env.sh my-site.example.com
set -eu
cd "$(dirname "$0")/.."

site=${1:?"give the address of the site, without https://"}
if grep -q '^SITE_ADDRESS=' .env; then
  echo "SITE_ADDRESS is already in .env, so nothing was changed" >&2
  exit 1
fi

admin_password=$(openssl rand -hex 8)
cat >> .env <<END

# The live site. These lines win over the same names above.
COMPOSE_FILE=docker-compose.yml:deploy/live.yml
SITE_ADDRESS=$site
PROVIDERS_FILE=config/providers.json
PLATFORM_DAILY_INR=100
POSTGRES_PASSWORD=$(openssl rand -hex 24)
REFUND_AGENT_KEY=tmt_$(openssl rand -hex 24)
EVAL_RUNNER_KEY=tmt_$(openssl rand -hex 24)
ADMIN_PASSWORD=$admin_password
END
chmod 600 .env
echo "Added the live settings for https://$site"
echo "The dashboard password is $admin_password"
