pipeline {
    agent { label 'built-in' }
    options { skipDefaultCheckout(); disableConcurrentBuilds(); timeout(time: 25, unit: 'MINUTES'); buildDiscarder(logRotator(numToKeepStr: '15')) }
    triggers { pollSCM('H/5 * * * *') }
    stages {
        stage('Checkout') {
            steps {
                script {
                    def revision = retry(3) { checkout scm }
                    env.GIT_COMMIT = revision.GIT_COMMIT
                }
            }
        }
        stage('Validate') {
            steps {
                sh '''
                    set -eu
                    docker version
                    test -s web/index.html
                    docker build -f ops/Dockerfile.test -t opspilot-tests:local .
                    docker run --rm --network none opspilot-tests:local
                '''
            }
        }
        stage('Build') {
            steps {
                sh '''
                    set -eu
                    docker build -t "opspilot-api:$GIT_COMMIT" .
                    docker build -t "opspilot-web:$GIT_COMMIT" web
                '''
            }
        }
        stage('Smoke test') {
            steps {
                sh '''
                    set -eu
                    docker run --rm --network none "opspilot-api:$GIT_COMMIT" python -c 'from app.main import app; assert app.title == "OpsPilot AI"'
                    image="opspilot-web:$GIT_COMMIT"
                    docker run --rm "$image" nginx -t
                    cid=$(docker run -d -p 127.0.0.1::80 "$image")
                    trap 'docker rm -f "$cid"' EXIT
                    address=$(docker port "$cid" 80/tcp)
                    for attempt in 1 2 3 4 5 6 7 8 9 10; do
                        if curl -fsS --max-time 4 "http://$address/" -o candidate.html && grep -q OpsPilot candidate.html; then
                            exit 0
                        fi
                        sleep 1
                    done
                    echo 'Candidate failed readiness check' >&2
                    exit 1
                '''
            }
        }
        stage('Deploy website') {
            steps { sh 'bash ops/deploy-web.sh "opspilot-web:$GIT_COMMIT"' }
        }
    }
    post {
        success { echo 'Verified on RHEL loopback port 8081' }
        failure { echo 'Check stage logs and running image before retrying.' }
    }
}
