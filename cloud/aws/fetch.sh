#!/bin/sh
# Copies the results and logs back: results/ and cloud/aws/.state/logs.
set -eu
cd "$(dirname "$0")" && . ./.state/instance
here=$(pwd)
RS="ssh -i $here/.state/key.pem -o UserKnownHostsFile=$here/.state/known_hosts"
rsync -az -e "$RS" "ubuntu@$ip:delivery-promises/results/" ../../results/
rsync -az -e "$RS" "ubuntu@$ip:logs/" .state/logs/
