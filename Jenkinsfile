pipeline {
    agent none

    options {
        timeout(time: 30, unit: 'MINUTES')
        skipDefaultCheckout(true)
        buildDiscarder(logRotator(numToKeepStr: '10', artifactNumToKeepStr: '5'))
        disableConcurrentBuilds()
    }

    parameters {
        booleanParam(name: 'KEEP_DEV_ALIVE', defaultValue: false, description: 'Zostaw środowisko DEV uruchomione po przejściu smoke testów (domyślnie zatrzymywane, aby oszczędzać RAM)')
        booleanParam(name: 'ENABLE_RABBIT_MANAGEMENT', defaultValue: false, description: 'Uruchom RabbitMQ z panelem Management UI (domyślnie lekki obraz rabbitmq:3-alpine)')
    }

    stages {
        // --- 1. POBRANIE KODU ---
        stage('Checkout') {
            agent any
            steps {
                deleteDir()
                checkout scm
                stash includes: '**/*', name: 'source'
            }
        }

        // --- 2. SEKWENCYJNE TESTY BACKENDU I FRONTENDU (bez piku RAM na 3.7 GiB VPS) ---
        stage('Tests & Static Analysis') {
            stages {
                stage('Backend Tests') {
                    agent {
                        docker {
                            image 'python:3.11-slim'
                            args '-u root -v pip-cache:/root/.cache/pip'
                        }
                    }
                    steps {
                        deleteDir()
                        unstash 'source'
                        sh '''
                            pip install -r backend/requirements.txt
                            pip install pytest httpx pytest-asyncio
                        '''
                        sh 'python -m py_compile backend/app/main.py'
                        sh 'mkdir -p test-results'
                        sh 'rm -f backend/*.db backend/app/*.db *.db'
                        sh '''
                            export PYTHONPATH=$PWD:$PWD/backend
                            export APP_ENV=development
                            export JWT_SECRET_KEY=$(python -c "import secrets; print(secrets.token_urlsafe(48))")
                            export ENCRYPTION_KEY=$(python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
                            export MANAGER_REGISTRATION_PIN=$(python -c "import secrets; print(secrets.randbelow(90000000) + 10000000)")
                            python -m pytest backend/tests -v -o asyncio_mode=auto --junitxml=test-results/backend-all.xml
                        '''
                    }
                    post {
                        always {
                            junit allowEmptyResults: true, testResults: 'test-results/*.xml'
                        }
                    }
                }

                stage('Frontend Analyze & Tests') {
                    agent {
                        docker {
                            image 'ghcr.io/cirruslabs/flutter:stable'
                            args '-u root -v pub-cache:/root/.pub-cache'
                        }
                    }
                    steps {
                        deleteDir()
                        unstash 'source'
                        dir('frontend') {
                            sh 'flutter pub get'
                            sh 'flutter analyze --no-fatal-infos --no-fatal-warnings'
                            sh 'flutter test'
                        }
                    }
                }
            }
        }

        // --- 3. BUDOWANIE FRONTENDU (WEB) ---
        stage('Frontend Build (Web)') {
            agent {
                docker {
                    image 'ghcr.io/cirruslabs/flutter:stable'
                    args '-u root -v pub-cache:/root/.pub-cache'
                }
            }
            steps {
                deleteDir()
                unstash 'source'
                script {
                    def flutterEnv = "dev"
                    def appVersion = "dev-build"
                    if (env.TAG_NAME?.startsWith("v")) {
                        flutterEnv = "prod"
                        appVersion = env.TAG_NAME
                    }
                    def buildDate = sh(script: "date +'%Y-%m-%d'", returnStdout: true).trim()
                    def vapidKey = env.FCM_VAPID_KEY ?: ""
                    try {
                        withCredentials([string(credentialsId: 'fcm-vapid-key', variable: 'JENKINS_VAPID_KEY')]) {
                            vapidKey = env.JENKINS_VAPID_KEY ?: vapidKey
                        }
                    } catch (Exception ignored) {
                        echo "ℹ️ Brak poświadczenia 'fcm-vapid-key' w Jenkinsie - używam zmiennej środowiskowej lub domyślnej konfiguracji."
                    }
                    dir('frontend') {
                        sh 'flutter clean'
                        sh 'flutter pub get'
                        sh "flutter build web --release --dart-define=ENV=${flutterEnv} --dart-define=APP_VERSION=${appVersion} --dart-define=BUILD_DATE=${buildDate} --dart-define=FCM_VAPID_KEY=${vapidKey}"
                    }
                }
                stash includes: 'frontend/build/web/**/*', name: 'flutter-web'
            }
        }

        // --- 4. SEKWENCYJNA BRAMKA PROD + EFEMERYCZNY DEPLOY DEV (Branch main) ---
        stage('DEV Deploy & Prod Readiness (main)') {
            when {
                branch 'main'
            }
            agent {
                docker {
                    image 'docker:cli'
                    args '-v /var/run/docker.sock:/var/run/docker.sock -u 0:0'
                }
            }
            steps {
                deleteDir()
                unstash 'source'
                unstash 'flutter-web'
                script {
                    def enableRabbitMgmt = params.ENABLE_RABBIT_MANAGEMENT == true
                    def rabbitImage = enableRabbitMgmt ? 'rabbitmq:3-management-alpine' : 'rabbitmq:3-alpine'
                    def rabbitDevMem = enableRabbitMgmt ? '384m' : '320m'
                    def rabbitDevMemBytes = enableRabbitMgmt ? 402653184 : 335544320
                    def rabbitDevWatermark = enableRabbitMgmt ? '256MiB' : '224MiB'
                    def rabbitDevPortArg = enableRabbitMgmt ? '-p 127.0.0.1:15673:15672' : ''

                    sh 'apk add --no-cache curl sed gzip || true'

                    echo "🛡️ 1. PRE-FLIGHT: weryfikacja poświadczeń, sieci i portów produkcyjnych..."
                    withCredentials([
                        string(credentialsId: 'github-token', variable: 'GH_TOKEN'),
                        string(credentialsId: 'jwt-secret-key', variable: 'JWT_SECRET'),
                        string(credentialsId: 'manager-pin', variable: 'MGR_PIN'),
                        string(credentialsId: 'google-client-id', variable: 'GOOGLE_CLIENT_ID'),
                        string(credentialsId: 'google-client-secret', variable: 'GOOGLE_CLIENT_SECRET'),
                        string(credentialsId: 'db-encryption-key', variable: 'ENCRYPTION_KEY'),
                        file(credentialsId: 'firebase-admin-key', variable: 'FIREBASE_KEY')
                    ]) {
                        echo "✅ Wszystkie poświadczenia produkcyjne Jenkins są dostępne."

                        sh '''
                            docker network inspect plannerv2-network >/dev/null 2>&1 || docker network create plannerv2-network || true
                            if docker port plannerv2-rabbitmq-dev 2>/dev/null | grep -q ':15672$'; then
                                echo "❌ BŁĄD PRE-FLIGHT: Kontener DEV zajmuje port produkcyjny 15672!"
                                exit 1
                            fi
                            if docker port plannerv2-nginx-dev 2>/dev/null | grep -q ':8090$'; then
                                echo "❌ BŁĄD PRE-FLIGHT: Kontener DEV zajmuje port produkcyjny 8090!"
                                exit 1
                            fi
                            if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-db 2>/dev/null)" = "true" ]; then
                                docker exec plannerv2-db pg_isready -U planner_user -d planner_db
                            fi
                        '''

                        echo "🐍 2. Jednorazowa budowa obrazów DEV (API + Solver Worker) i walidacja pre-flight..."
                        sh '''
                            docker build -t plannerv2-backend:dev ./backend
                            docker build -f ./backend/Dockerfile.solver -t plannerv2-solver-worker:dev ./backend

                            docker run --rm plannerv2-solver-worker:dev python -m app.workers.smoke_check --mode=worker
                            docker run --rm plannerv2-backend:dev python -m app.workers.smoke_check --mode=worker

                            HEADS_COUNT=$(docker run --rm plannerv2-backend:dev sh -c "alembic heads | wc -l" | tr -d ' \\r\\n')
                            if [ "$HEADS_COUNT" -ne 1 ]; then
                                echo "❌ BŁĄD PRE-FLIGHT: Drzewo migracji Alembic ma nieprawidłową liczbę heads ($HEADS_COUNT)!"
                                docker run --rm plannerv2-backend:dev alembic heads
                                exit 1
                            fi
                        '''

                        echo "🗄️ 3. Start/weryfikacja bazy DEV (postgres:15) oraz RabbitMQ DEV (${rabbitImage})..."
                        sh """
                            if docker inspect plannerv2-db-dev >/dev/null 2>&1; then
                                if [ "\$(docker inspect -f '{{.State.Running}}' plannerv2-db-dev 2>/dev/null)" != "true" ]; then
                                    echo "🗄️ Uruchamiam istniejącą bazę DEV..."
                                    docker start plannerv2-db-dev
                                else
                                    echo "✅ Baza DEV już działa."
                                fi
                            else
                                echo "🗄️ Tworzę bazę DEV (postgres:15, memory=256m)..."
                                docker run -d --name plannerv2-db-dev --network plannerv2-network \\
                                  --memory="256m" \\
                                  -e POSTGRES_USER=planner_user -e POSTGRES_PASSWORD=planner_password -e POSTGRES_DB=planner_db \\
                                  -v plannerv2_postgres_data_dev:/var/lib/postgresql/data \\
                                  --restart unless-stopped postgres:15 \\
                                  -c shared_buffers=64MB -c work_mem=2MB -c maintenance_work_mem=32MB -c max_connections=50
                            fi

                            DB_DEV_OK=false
                            for i in \$(seq 1 15); do
                                if docker exec plannerv2-db-dev pg_isready -U planner_user -d planner_db >/dev/null 2>&1; then
                                    DB_DEV_OK=true
                                    break
                                fi
                                sleep 2
                            done
                            if [ "\$DB_DEV_OK" != "true" ]; then
                                echo "❌ BŁĄD: Baza DEV nie odpowiedziała na pg_isready!"
                                exit 1
                            fi

                            echo "vm_memory_high_watermark.absolute = ${rabbitDevWatermark}" > /tmp/rmq-dev-memory.conf
                            CURRENT_RMQ_DEV_IMG="\$(docker inspect -f '{{.Config.Image}}' plannerv2-rabbitmq-dev 2>/dev/null || echo '')"
                            CURRENT_RMQ_DEV_MEM="\$(docker inspect -f '{{.HostConfig.Memory}}' plannerv2-rabbitmq-dev 2>/dev/null || echo '0')"
                            RMQ_DEV_RUNNING="\$(docker inspect -f '{{.State.Running}}' plannerv2-rabbitmq-dev 2>/dev/null || echo 'false')"
                            CURRENT_WM_OK=false
                            if [ "\$RMQ_DEV_RUNNING" = "true" ]; then
                                if docker exec plannerv2-rabbitmq-dev grep -q '${rabbitDevWatermark}' /etc/rabbitmq/conf.d/20-memory.conf 2>/dev/null; then
                                    CURRENT_WM_OK=true
                                fi
                            fi
                            HAS_PROD_PORT=false
                            if docker port plannerv2-rabbitmq-dev 2>/dev/null | grep -q ':15672\$'; then
                                HAS_PROD_PORT=true
                            fi
                            RECREATE_RMQ_DEV=false
                            if [ "\$CURRENT_RMQ_DEV_IMG" != "${rabbitImage}" ] || [ "\$HAS_PROD_PORT" = "true" ] || [ "\$CURRENT_RMQ_DEV_MEM" -lt ${rabbitDevMemBytes} ]; then
                                RECREATE_RMQ_DEV=true
                            elif [ "\$RMQ_DEV_RUNNING" = "true" ] && [ "\$CURRENT_WM_OK" != "true" ]; then
                                RECREATE_RMQ_DEV=true
                            fi

                            if [ "\$RECREATE_RMQ_DEV" = "true" ]; then
                                echo "🐇 Tworzę kontener RabbitMQ DEV (${rabbitImage}, memory=${rabbitDevMem}, watermark=${rabbitDevWatermark})..."
                                docker rm -f plannerv2-rabbitmq-dev plannerv2-redis-dev || true
                                docker create --name plannerv2-rabbitmq-dev --network plannerv2-network \\
                                  --memory="${rabbitDevMem}" \\
                                  ${rabbitDevPortArg} \\
                                  -e RABBITMQ_DEFAULT_USER=planner -e RABBITMQ_DEFAULT_PASS=planner_secret \\
                                  -v plannerv2_rabbitmq_data_dev:/var/lib/rabbitmq \\
                                  --restart unless-stopped ${rabbitImage}
                                docker cp /tmp/rmq-dev-memory.conf plannerv2-rabbitmq-dev:/etc/rabbitmq/conf.d/20-memory.conf
                                docker start plannerv2-rabbitmq-dev
                            elif [ "\$(docker inspect -f '{{.State.Running}}' plannerv2-rabbitmq-dev 2>/dev/null)" != "true" ]; then
                                echo "🐇 Uruchamiam istniejący RabbitMQ DEV z konfiguracją 20-memory.conf (watermark=${rabbitDevWatermark})..."
                                docker cp /tmp/rmq-dev-memory.conf plannerv2-rabbitmq-dev:/etc/rabbitmq/conf.d/20-memory.conf
                                docker start plannerv2-rabbitmq-dev
                            else
                                echo "✅ RabbitMQ DEV (${rabbitImage}, watermark=${rabbitDevWatermark}) już działa."
                            fi
                            rm -f /tmp/rmq-dev-memory.conf

                            RMQ_DEV_OK=false
                            for i in \$(seq 1 15); do
                                if docker exec plannerv2-rabbitmq-dev rabbitmq-diagnostics -q ping >/dev/null 2>&1; then
                                    RMQ_DEV_OK=true
                                    break
                                fi
                                sleep 2
                            done
                            if [ "\$RMQ_DEV_OK" != "true" ]; then
                                echo "❌ BŁĄD: RabbitMQ DEV nie odpowiedział na ping!"
                                docker logs plannerv2-rabbitmq-dev | tail -n 40 || true
                                exit 1
                            fi
                        """

                        echo "💾 4. Wykonywanie skompresowanej kopii zapasowej bazy DEV (retencja 7 dni)..."
                        sh '''
                            mkdir -p db_backups_dev
                            if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-db-dev 2>/dev/null)" = "true" ]; then
                                docker exec plannerv2-db-dev psql -U planner_user -d planner_db -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'planner_db' AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%';" >/dev/null 2>&1 || true
                                BACKUP_FILE="db_backups_dev/backup_dev_$(date +%Y%m%d_%H%M%S).sql"
                                if timeout 60s docker exec plannerv2-db-dev pg_dump --lock-wait-timeout=15000 -U planner_user planner_db > "$BACKUP_FILE"; then
                                    gzip -f "$BACKUP_FILE"
                                    echo "✅ Kopia zapisana: ${BACKUP_FILE}.gz"
                                else
                                    rm -f "$BACKUP_FILE"
                                    echo "⚠️ Błąd podczas zrzutu bazy DEV"
                                fi
                                find db_backups_dev -type f \\( -name "*.sql.gz" -o -name "*.sql" \\) -mtime +7 -delete || true
                            else
                                echo "⚠️ Kontener bazy DEV nie działa, pomijam zrzut."
                            fi
                        '''

                        echo "🚀 5. Uruchamianie Backend DEV (Blue-Green) i Solver Worker DEV..."
                        sh 'docker stop plannerv2-backend-dev-new || true'
                        sh 'docker rm -f plannerv2-backend-dev-new || true'

                        sh """
                            docker create --name plannerv2-backend-dev-new --network plannerv2-network \\
                            -v plannerv2_logs_dev:/app/logs \\
                            -e APP_ENV="development" \\
                            -e DATABASE_URL="postgresql://planner_user:planner_password@plannerv2-db-dev:5432/planner_db" \\
                            -e RABBITMQ_URL="amqp://planner:planner_secret@plannerv2-rabbitmq-dev:5672/" \\
                            -e USE_ASYNC_WORKER="true" \\
                            -e USE_ASYNC_ANALYTICS_WORKER="false" \\
                            -e DB_POOL_SIZE="5" \\
                            -e DB_MAX_OVERFLOW="5" \\
                            -e GITHUB_TOKEN="\${GH_TOKEN}" \\
                            -e JWT_SECRET_KEY="\${JWT_SECRET}" \\
                            -e MANAGER_REGISTRATION_PIN="\${MGR_PIN}" \\
                            -e GOOGLE_CLIENT_ID="\${GOOGLE_CLIENT_ID}" \\
                            -e GOOGLE_CLIENT_SECRET="\${GOOGLE_CLIENT_SECRET}" \\
                            -e ENCRYPTION_KEY="\${ENCRYPTION_KEY}" \\
                            -e ALLOWED_ORIGINS="http://46.225.49.0:8091" \\
                            -e GOOGLE_APPLICATION_CREDENTIALS="/app/firebase-admin-key.json" \\
                            --memory="256m" \\
                            --restart unless-stopped plannerv2-backend:dev

                            docker cp "\${FIREBASE_KEY}" plannerv2-backend-dev-new:/app/firebase-admin-key.json
                            docker exec plannerv2-db-dev psql -U planner_user -d planner_db -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'planner_db' AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%';" >/dev/null 2>&1 || true
                            docker start plannerv2-backend-dev-new

                            docker stop plannerv2-worker-dev plannerv2-solver-worker-dev plannerv2-analytics-worker-dev || true
                            docker rm -f plannerv2-worker-dev plannerv2-solver-worker-dev plannerv2-analytics-worker-dev || true

                            docker run -d --name plannerv2-solver-worker-dev --network plannerv2-network \\
                            -e RABBITMQ_URL="amqp://planner:planner_secret@plannerv2-rabbitmq-dev:5672/" \\
                            -e USE_ASYNC_WORKER="true" \\
                            -e PYTHONPATH="/app/backend:/app" \\
                            --cpus="0.5" --memory="384m" \\
                            --restart unless-stopped plannerv2-solver-worker:dev python -m app.workers.solver_worker
                        """
                    }

                    sh 'sleep 10'

                    echo "🔍 Weryfikacja nowego Backendu DEV i Migracji..."
                    sh '''
                        HEALTH_OK=false
                        if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-backend-dev-new 2>/dev/null)" != "true" ]; then
                            echo "❌ Nowy Backend DEV upadł podczas startu! Logi:"
                            docker logs plannerv2-backend-dev-new
                            docker rm -f plannerv2-backend-dev-new
                            exit 1
                        fi

                        for i in $(seq 1 20); do
                            if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-backend-dev-new 2>/dev/null)" != "true" ]; then
                                echo "❌ Kontener plannerv2-backend-dev-new zatrzymał się przedwcześnie! Logi:"
                                docker logs plannerv2-backend-dev-new
                                break
                            fi

                            HEALTH=$(docker exec plannerv2-backend-dev-new curl -sf http://localhost:8000/health 2>/dev/null || echo '{}')
                            echo "Health response from new: $HEALTH"
                            if echo "$HEALTH" | grep -q '"migration_current":true'; then
                                echo "✅ Migracje bazy DEV aktualne na nowym kontenerze"
                                HEALTH_OK=true
                                break
                            else
                                echo "⚠️ Próba $i: Migracje nie gotowe, czekam..."
                                if [ "$i" -eq 5 ]; then
                                    echo "⚠️ Migracje DEV trwają dłużej niż 25s, zwalniam blokady tabel starego backendu..."
                                    docker stop plannerv2-backend-dev || true
                                    docker exec plannerv2-db-dev psql -U planner_user -d planner_db -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'planner_db' AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%';" >/dev/null 2>&1 || true
                                fi
                                sleep 5
                            fi
                        done

                        if [ "$HEALTH_OK" = "false" ]; then
                            echo "❌ BŁĄD: Nowy kontener Backendu nie wstał poprawnie!"
                            echo "Zabijam i usuwam nowy kontener, zachowując stary system."
                            docker logs plannerv2-backend-dev-new
                            docker rm -f plannerv2-backend-dev-new
                            exit 1
                        fi

                        echo "✅ Nowy Backend DEV sprawdzony. Zastępowanie starego..."
                        docker stop plannerv2-backend-dev || true
                        docker rm -f plannerv2-backend-dev || true
                        docker rename plannerv2-backend-dev-new plannerv2-backend-dev
                    '''

                    echo "🔧 Nginx DEV Setup..."
                    sh 'git checkout nginx/nginx.conf || true'
                    sh "sed -i 's/plannerv2-backend/plannerv2-backend-dev/g' nginx/nginx.conf"

                    sh '''
                        if docker inspect plannerv2-nginx-dev >/dev/null 2>&1; then
                            if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-nginx-dev 2>/dev/null)" != "true" ]; then
                                docker start plannerv2-nginx-dev
                                sleep 3
                            fi
                        else
                            docker run -d --name plannerv2-nginx-dev --network plannerv2-network --memory="64m" -p 8091:80 --restart unless-stopped nginx:alpine
                            sleep 5
                        fi
                    '''

                    sh '''
                        echo "⏳ Sprawdzam widoczność Backendu..."
                        DNS_OK=false
                        for i in 1 2 3 4 5 6; do
                            if docker exec plannerv2-nginx-dev ping -c 1 plannerv2-backend-dev; then
                                echo "✅ Połączenie OK!"
                                DNS_OK=true
                                break
                            else
                                echo "⚠️ Próba $i: Backend nie odpowiada, czekam..."
                                sleep 5
                            fi
                        done

                        if [ "$DNS_OK" = "false" ]; then
                            echo "❌ BŁĄD SIECI: Nginx nie widzi Backendu."
                            echo "🔍 Logi Backendu:"
                            docker logs plannerv2-backend-dev
                            exit 1
                        fi
                    '''

                    sh '''
                        docker exec plannerv2-nginx-dev mkdir -p /var/www/plannerv2/web
                        docker exec plannerv2-nginx-dev mkdir -p /var/www/plannerv2/static
                        docker cp frontend/build/web/. plannerv2-nginx-dev:/var/www/plannerv2/web/
                        docker cp nginx/static/. plannerv2-nginx-dev:/var/www/plannerv2/static/
                        docker cp nginx/nginx.conf plannerv2-nginx-dev:/etc/nginx/nginx.conf

                        echo "🔄 Przeładowanie Nginxa..."
                        docker exec plannerv2-nginx-dev nginx -s reload
                    '''

                    echo "🧪 Smoke Tests (DEV): Weryfikacja /health, /firebase-messaging-sw.js, workera i E2E RabbitMQ -> CP-SAT..."
                    sh '''
                        docker exec plannerv2-nginx-dev apk add --no-cache curl >/dev/null 2>&1 || true
                        docker exec plannerv2-nginx-dev curl -sf http://localhost/health | grep -q '"status":"ok"'
                        docker exec plannerv2-nginx-dev curl -sf http://localhost/firebase-messaging-sw.js | grep -q 'firebase'
                        [ "$(docker inspect -f '{{.State.Running}}' plannerv2-solver-worker-dev 2>/dev/null)" = "true" ]
                        docker exec plannerv2-solver-worker-dev python -m app.workers.smoke_check --mode=worker
                        timeout 45s docker exec plannerv2-backend-dev python -m app.workers.smoke_check --mode=backend-e2e
                        echo "✅ Smoke Tests DEV zakończone sukcesem!"
                    '''

                    echo "🧹 Czyszczenie nieużywanych obrazów Docker i build cache..."
                    sh 'docker image prune -f || true; docker builder prune -f --filter "until=72h" || true'

                    echo "✅ Bramka Prod Readiness oraz smoke testy DEV zakończone sukcesem!"
                }
            }
            post {
                always {
                    script {
                        if (params.KEEP_DEV_ALIVE != true) {
                            echo "💤 KEEP_DEV_ALIVE=false - zatrzymuję efemeryczne kontenery DEV (wolumeny zachowane)..."
                            sh '''
                                docker stop plannerv2-nginx-dev plannerv2-backend-dev plannerv2-backend-dev-new plannerv2-solver-worker-dev plannerv2-analytics-worker-dev plannerv2-rabbitmq-dev plannerv2-db-dev >/dev/null 2>&1 || true
                            '''
                        } else {
                            echo "🔥 KEEP_DEV_ALIVE=true - środowisko DEV pozostaje uruchomione na porcie 8091."
                        }
                    }
                }
            }
        }

        // --- 5. DEPLOY NA PROD (Tylko Tagi v*) ---
        stage('Deploy to PRODUCTION') {
            when {
                tag "v*"
            }
            agent {
                docker {
                    image 'docker:cli'
                    args '-v /var/run/docker.sock:/var/run/docker.sock -u 0:0'
                }
            }
            steps {
                deleteDir()
                unstash 'source'
                unstash 'flutter-web'
                script {
                    def enableRabbitMgmt = params.ENABLE_RABBIT_MANAGEMENT == true
                    def rabbitImage = enableRabbitMgmt ? 'rabbitmq:3-management-alpine' : 'rabbitmq:3-alpine'
                    def rabbitProdMem = enableRabbitMgmt ? '448m' : '384m'
                    def rabbitPortArg = enableRabbitMgmt ? '-p 127.0.0.1:15672:15672' : ''

                    echo "🚀 DEPLOY PRODUKCJI: ${env.TAG_NAME}"
                    sh 'apk add --no-cache curl gzip || true'

                    echo "🧹 START BAZY PROD (postgres:15) I RABBITMQ PROD (${rabbitImage})..."
                    sh 'docker network create plannerv2-network || true'

                    sh """
                        if docker inspect plannerv2-db >/dev/null 2>&1; then
                            if [ "\$(docker inspect -f '{{.State.Running}}' plannerv2-db 2>/dev/null)" != "true" ]; then
                                echo "🗄️ Uruchamiam istniejącą bazę PROD..."
                                docker start plannerv2-db
                                sleep 5
                            else
                                echo "✅ Baza PROD już działa. Pomijam uruchamianie."
                            fi
                        else
                            docker run -d --name plannerv2-db --network plannerv2-network \\
                              --memory="384m" \\
                              -e POSTGRES_USER=planner_user -e POSTGRES_PASSWORD=planner_password -e POSTGRES_DB=planner_db \\
                              -v plannerv2_postgres_data:/var/lib/postgresql/data \\
                              --restart unless-stopped postgres:15 \\
                              -c shared_buffers=64MB -c work_mem=2MB -c maintenance_work_mem=32MB -c max_connections=50
                            sleep 10
                        fi

                        if docker port plannerv2-rabbitmq-dev 2>/dev/null | grep -q ':15672\$'; then
                            echo "🔄 Zwalnianie portu 15672 przez RabbitMQ DEV..."
                            docker stop plannerv2-rabbitmq-dev || true
                        fi

                        echo "vm_memory_high_watermark.absolute = 256MiB" > /tmp/rmq-prod-memory.conf
                        CURRENT_RMQ_IMG="\$(docker inspect -f '{{.Config.Image}}' plannerv2-rabbitmq 2>/dev/null || echo '')"
                        CURRENT_WM_OK=false
                        if [ "\$(docker inspect -f '{{.State.Running}}' plannerv2-rabbitmq 2>/dev/null)" = "true" ]; then
                            if docker exec plannerv2-rabbitmq grep -q '256MiB' /etc/rabbitmq/conf.d/20-memory.conf 2>/dev/null; then
                                CURRENT_WM_OK=true
                            fi
                        fi

                        if [ "\$CURRENT_RMQ_IMG" != "${rabbitImage}" ] || [ "\$CURRENT_WM_OK" != "true" ]; then
                            echo "🐇 (Re)tworzę RabbitMQ PROD (${rabbitImage}, memory=${rabbitProdMem}, watermark=256MiB)..."
                            docker rm -f plannerv2-rabbitmq plannerv2-redis || true
                            docker create --name plannerv2-rabbitmq --network plannerv2-network \\
                              --memory="${rabbitProdMem}" \\
                              ${rabbitPortArg} \\
                              -e RABBITMQ_DEFAULT_USER=planner -e RABBITMQ_DEFAULT_PASS=planner_secret \\
                              -v plannerv2_rabbitmq_data:/var/lib/rabbitmq \\
                              --restart unless-stopped ${rabbitImage}
                            docker cp /tmp/rmq-prod-memory.conf plannerv2-rabbitmq:/etc/rabbitmq/conf.d/20-memory.conf
                            docker start plannerv2-rabbitmq
                        else
                            echo "✅ RabbitMQ PROD (${rabbitImage}, watermark=256MiB) już działa."
                        fi
                        rm -f /tmp/rmq-prod-memory.conf

                        RMQ_PROD_OK=false
                        for i in \$(seq 1 15); do
                            if docker exec plannerv2-rabbitmq rabbitmq-diagnostics -q ping >/dev/null 2>&1; then
                                RMQ_PROD_OK=true
                                break
                            fi
                            sleep 2
                        done
                        if [ "\$RMQ_PROD_OK" != "true" ]; then
                            echo "❌ BŁĄD: RabbitMQ PROD nie odpowiedział na ping!"
                            docker logs plannerv2-rabbitmq | tail -n 40 || true
                            exit 1
                        fi
                    """

                    echo "💾 Wykonywanie skompresowanej kopii zapasowej bazy PROD (retencja 7 dni)..."
                    sh '''
                        mkdir -p db_backups_prod
                        if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-db 2>/dev/null)" = "true" ]; then
                            docker exec plannerv2-db psql -U planner_user -d planner_db -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'planner_db' AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%';" >/dev/null 2>&1 || true
                            BACKUP_FILE="db_backups_prod/backup_prod_$(date +%Y%m%d_%H%M%S).sql"
                            if timeout 60s docker exec plannerv2-db pg_dump --lock-wait-timeout=15000 -U planner_user planner_db > "$BACKUP_FILE"; then
                                gzip -f "$BACKUP_FILE"
                                echo "✅ Kopia zapisana: ${BACKUP_FILE}.gz"
                            else
                                rm -f "$BACKUP_FILE"
                                echo "⚠️ Błąd podczas zrzutu bazy PROD"
                            fi
                            find db_backups_prod -type f \\( -name "*.sql.gz" -o -name "*.sql" \\) -mtime +7 -delete || true
                        else
                            echo "⚠️ Kontener bazy PROD nie działa, pomijam zrzut."
                        fi
                    '''

                    echo "🐍 Budowa i uruchamianie nowego Backend PROD oraz Solver Worker PROD (Blue-Green)..."
                    sh 'docker build -t plannerv2-backend:latest ./backend'
                    sh 'docker build -f ./backend/Dockerfile.solver -t plannerv2-solver-worker:latest ./backend'

                    sh 'docker stop plannerv2-backend-new || true'
                    sh 'docker rm -f plannerv2-backend-new || true'

                    withCredentials([
                        string(credentialsId: 'github-token', variable: 'GH_TOKEN'),
                        string(credentialsId: 'jwt-secret-key', variable: 'JWT_SECRET'),
                        string(credentialsId: 'manager-pin', variable: 'MGR_PIN'),
                        string(credentialsId: 'google-client-id', variable: 'GOOGLE_CLIENT_ID'),
                        string(credentialsId: 'google-client-secret', variable: 'GOOGLE_CLIENT_SECRET'),
                        string(credentialsId: 'db-encryption-key', variable: 'ENCRYPTION_KEY'),
                        file(credentialsId: 'firebase-admin-key', variable: 'FIREBASE_KEY')
                    ]) {
                        sh """
                            docker create --name plannerv2-backend-new --network plannerv2-network \\
                            -v plannerv2_logs:/app/logs \\
                            -e APP_ENV="production" \\
                            -e DATABASE_URL="postgresql://planner_user:planner_password@plannerv2-db:5432/planner_db" \\
                            -e RABBITMQ_URL="amqp://planner:planner_secret@plannerv2-rabbitmq:5672/" \\
                            -e USE_ASYNC_WORKER="true" \\
                            -e USE_ASYNC_ANALYTICS_WORKER="false" \\
                            -e DB_POOL_SIZE="5" \\
                            -e DB_MAX_OVERFLOW="10" \\
                            -e GITHUB_TOKEN="\${GH_TOKEN}" \\
                            -e JWT_SECRET_KEY="\${JWT_SECRET}" \\
                            -e MANAGER_REGISTRATION_PIN="\${MGR_PIN}" \\
                            -e GOOGLE_CLIENT_ID="\${GOOGLE_CLIENT_ID}" \\
                            -e GOOGLE_CLIENT_SECRET="\${GOOGLE_CLIENT_SECRET}" \\
                            -e ENCRYPTION_KEY="\${ENCRYPTION_KEY}" \\
                            -e ALLOWED_ORIGINS="https://restoplan.pl,http://46.225.49.0" \\
                            -e GOOGLE_APPLICATION_CREDENTIALS="/app/firebase-admin-key.json" \\
                            --memory="384m" \\
                            --restart unless-stopped plannerv2-backend:latest

                            docker cp "\${FIREBASE_KEY}" plannerv2-backend-new:/app/firebase-admin-key.json
                            docker exec plannerv2-db psql -U planner_user -d planner_db -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'planner_db' AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%';" >/dev/null 2>&1 || true
                            docker start plannerv2-backend-new

                            docker stop plannerv2-worker plannerv2-solver-worker plannerv2-analytics-worker || true
                            docker rm -f plannerv2-worker plannerv2-solver-worker plannerv2-analytics-worker || true

                            docker run -d --name plannerv2-solver-worker --network plannerv2-network \\
                            -e RABBITMQ_URL="amqp://planner:planner_secret@plannerv2-rabbitmq:5672/" \\
                            -e USE_ASYNC_WORKER="true" \\
                            -e PYTHONPATH="/app/backend:/app" \\
                            --cpus="1.0" --memory="512m" \\
                            --restart unless-stopped plannerv2-solver-worker:latest python -m app.workers.solver_worker
                        """
                    }
                    sh 'sleep 10'

                    echo "🔍 Weryfikacja nowego Backendu PROD i Migracji..."
                    sh '''
                        HEALTH_OK=false
                        if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-backend-new 2>/dev/null)" != "true" ]; then
                            echo "❌ Nowy Backend PROD upadł podczas startu! Logi:"
                            docker logs plannerv2-backend-new
                            docker rm -f plannerv2-backend-new
                            exit 1
                        fi

                        for i in $(seq 1 20); do
                            if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-backend-new 2>/dev/null)" != "true" ]; then
                                echo "❌ Kontener plannerv2-backend-new zatrzymał się przedwcześnie! Logi:"
                                docker logs plannerv2-backend-new
                                break
                            fi

                            HEALTH=$(docker exec plannerv2-backend-new curl -sf http://localhost:8000/health 2>/dev/null || echo '{}')
                            echo "Health response from new: $HEALTH"
                            if echo "$HEALTH" | grep -q '"migration_current":true'; then
                                echo "✅ Migracje bazy PROD aktualne na nowym kontenerze"
                                HEALTH_OK=true
                                break
                            else
                                echo "⚠️ Próba $i: Migracje nie gotowe, czekam..."
                                if [ "$i" -eq 5 ]; then
                                    echo "⚠️ Migracje PROD trwają dłużej niż 25s, zwalniam blokady tabel starego backendu..."
                                    docker stop plannerv2-backend || true
                                    docker exec plannerv2-db psql -U planner_user -d planner_db -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'planner_db' AND pid <> pg_backend_pid() AND query NOT LIKE '%alembic%' AND query NOT LIKE '%pg_stat_activity%';" >/dev/null 2>&1 || true
                                fi
                                sleep 5
                            fi
                        done

                        if [ "$HEALTH_OK" = "false" ]; then
                            echo "❌ BŁĄD: Nowy kontener Backendu nie wstał poprawnie!"
                            echo "Zabijam i usuwam nowy kontener, zachowując stary system."
                            docker logs plannerv2-backend-new
                            docker rm -f plannerv2-backend-new
                            exit 1
                        fi

                        echo "✅ Nowy Backend PROD sprawdzony. Zastępowanie starego..."
                        docker stop plannerv2-backend || true
                        docker rm -f plannerv2-backend || true
                        docker rename plannerv2-backend-new plannerv2-backend
                    '''

                    sh 'git checkout nginx/nginx.conf || true'

                    sh '''
                        if [ "$(docker inspect -f '{{.State.Running}}' plannerv2-nginx 2>/dev/null)" != "true" ]; then
                             docker rm -f plannerv2-nginx || true
                             docker run -d --name plannerv2-nginx --network plannerv2-network --memory="64m" -p 8090:80 --restart unless-stopped nginx:alpine
                             sleep 5
                        fi
                    '''

                    sh '''
                        echo "⏳ Sprawdzam DNS dla Produkcji..."
                        DNS_OK=false
                        for i in 1 2 3 4 5; do
                            if docker exec plannerv2-nginx ping -c 1 plannerv2-backend; then
                                echo "✅ DNS OK"
                                DNS_OK=true
                                break
                            else
                                sleep 5
                            fi
                        done

                        if [ "$DNS_OK" = "false" ]; then
                            exit 1
                        fi
                    '''

                    sh '''
                        docker exec plannerv2-nginx mkdir -p /var/www/plannerv2/web
                        docker exec plannerv2-nginx mkdir -p /var/www/plannerv2/static
                        docker cp frontend/build/web/. plannerv2-nginx:/var/www/plannerv2/web/
                        docker cp nginx/static/. plannerv2-nginx:/var/www/plannerv2/static/
                        docker cp nginx/nginx.conf plannerv2-nginx:/etc/nginx/nginx.conf
                        docker exec plannerv2-nginx nginx -s reload
                    '''

                    echo "🧪 Smoke Tests (PROD): Weryfikacja /health, /firebase-messaging-sw.js, workera i E2E RabbitMQ -> CP-SAT..."
                    sh '''
                        docker exec plannerv2-nginx apk add --no-cache curl >/dev/null 2>&1 || true
                        docker exec plannerv2-nginx curl -sf http://localhost/health | grep -q '"status":"ok"'
                        docker exec plannerv2-nginx curl -sf http://localhost/firebase-messaging-sw.js | grep -q 'firebase'
                        [ "$(docker inspect -f '{{.State.Running}}' plannerv2-solver-worker 2>/dev/null)" = "true" ]
                        docker exec plannerv2-solver-worker python -m app.workers.smoke_check --mode=worker
                        timeout 45s docker exec plannerv2-backend python -m app.workers.smoke_check --mode=backend-e2e
                        echo "✅ Smoke Tests PROD zakończone sukcesem!"
                    '''

                    echo "🧹 Czyszczenie nieużywanych obrazów Docker i build cache..."
                    sh 'docker image prune -f || true; docker builder prune -f --filter "until=72h" || true'

                    echo "✅ PRODUKCJA Wdrożona!"
                }
            }
        }
    }

    post {
        success { echo '✅ Pipeline OK' }
        failure { echo '❌ Pipeline FAILED' }
    }
}
