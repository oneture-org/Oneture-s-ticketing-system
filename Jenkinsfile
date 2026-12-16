pipeline {
    agent { label 'helpdesk-host' }

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timestamps()
    }

    triggers {
        pollSCM('H/2 * * * *')
    }

    parameters {
        string(name: 'ECR_REPOSITORY_URI', defaultValue: '', trim: true,
               description: 'Optional override for the ECR repository URI configured on the agent')
        booleanParam(name: 'DEPLOY', defaultValue: false,
                     description: 'Deploy after publishing when automatic deployment is disabled')
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
            }
        }

        stage('Build and publish') {
            steps {
                sh 'bash deployment/pipeline/publish.sh'
                archiveArtifacts artifacts: 'helpdesk-image.txt'
            }
        }

        stage('Deploy') {
            when {
                expression { params.DEPLOY || env.HELPDESK_AUTO_DEPLOY == 'true' }
            }
            steps {
                sh 'rm -f previous-helpdesk-image.txt'
                sh 'bash deployment/pipeline/deploy.sh "$(cat helpdesk-image.txt)" previous-helpdesk-image.txt'
            }
            post {
                always {
                    archiveArtifacts artifacts: 'previous-helpdesk-image.txt', allowEmptyArchive: true
                }
            }
        }

        stage('Promote release') {
            when {
                expression { params.DEPLOY || env.HELPDESK_AUTO_DEPLOY == 'true' }
            }
            steps {
                retry(2) {
                    sh 'bash deployment/pipeline/promote.sh "$(cat helpdesk-image.txt)"'
                }
            }
        }

        stage('Deploy Caddy') {
            when {
                expression { params.DEPLOY || env.HELPDESK_AUTO_DEPLOY == 'true' }
            }
            steps {
                sh 'bash deployment/caddy/deploy.sh "$(cat helpdesk-image.txt)"'
            }
        }
    }
}
