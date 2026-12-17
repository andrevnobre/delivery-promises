# cloud/aws

The seed 42 measurement on one EC2 instance (protocol amendment 4). Needs the AWS CLI, logged in.

    ./up.sh          # m7g.4xlarge in eu-west-1, SSH only from this machine
    ./setup.sh       # toolchains, the repository at HEAD, the seed 42 data
    ./ssh.sh 'tmux new -d -s runs bash ~/delivery-promises/cloud/aws/final-runs.sh'
    ./ssh.sh 'tmux new -d -s search bash ~/delivery-promises/cloud/aws/final-search-runs.sh "w M"'   # Phase 6 (#42): P was "p M" "p L"
    ./ssh.sh 'tmux new -d -s geo bash ~/delivery-promises/cloud/aws/final-geo-runs.sh'                    # Phase 7 (#52): H and X at M and L
    ./ssh.sh cat logs/progress
    ./fetch.sh       # results/ back here
    ./down.sh        # terminate and delete everything it created

Every run records the instance type, the zone and the commit in its `env.json`.
