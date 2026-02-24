# 1. Python 3.11 슬림 버전 사용 (가볍고 빠름)
FROM python:3.11-slim

# 2. 작업 디렉토리 설정
WORKDIR /app

# 3. 필수 시스템 패키지 설치
# - curl, unzip: Bun 설치용
# - build-essential: bcrypt, polars 등 컴파일 필요한 라이브러리용
# - git: 가끔 Reflex가 내부적으로 git을 쓸 때가 있음
RUN apt-get update && apt-get install -y \
    curl \
    unzip \
    git \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# 4. Bun 설치 (Reflex 프론트엔드 빌드용)
# Reflex가 내부적으로 설치하기도 하지만, Docker에서는 명시하는 게 안전합니다.
ENV BUN_INSTALL="/root/.bun"
ENV PATH="$BUN_INSTALL/bin:$PATH"
RUN curl -fsSL https://bun.sh/install | bash

# 5. 파이썬 라이브러리 설치
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 6. 소스 코드 복사
COPY . .

# 7. Reflex 초기화 (필요한 노드 패키지 설치 등)
RUN reflex init

# 8. 운영 환경(Prod)용 프론트엔드 빌드
# 이 과정이 조금 오래 걸릴 수 있습니다 (React 빌드)
RUN reflex export --frontend-only --no-zip

# 9. 포트 설정 (Fly.io는 기본적으로 8080을 씁니다)
ENV PORT=8080
EXPOSE 8080

# 10. 실행 명령
# --env prod: 프로덕션 모드
# --backend-host 0.0.0.0: 외부 접속 허용
CMD ["reflex", "run", "--env", "prod", "--backend-host", "0.0.0.0"]