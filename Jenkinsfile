pipeline {
    agent { label 'helpdesk-host' }

    options {
        skipDefaultCheckout()
        disableConcurrentBuilds()
        timestamps()
    }

    parameters {
        string(name: 'ECR_REPOSITORY_URI', defaultValue: '', trim: true,
               description: 'Private ECR repository URI, without a tag')
        booleanParam(name: 'DEPLOY', defaultValue: false,
                     description: 'Update the Helpdesk EC2 stack after publishing the image')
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
                expression { params.DEPLOY }
            }
            steps {
                sh 'bash deployment/pipeline/deploy.sh "$(cat helpdesk-image.txt)"'
            }
        }
    }
}
