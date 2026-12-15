#!/bin/sh
# ssh.sh [command...]: a shell (or a command) on the measurement instance.
cd "$(dirname "$0")" && . ./.state/instance
exec ssh -i .state/key.pem -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=.state/known_hosts -o ServerAliveInterval=30 "ubuntu@$ip" "$@"
