#!/bin/bash
# ==============================================================================
# Script de Backup Automatizado para Amazon S3 (AWS Production Readiness)
# ==============================================================================
# Este script cria um snapshot compactado da base vetorial ChromaDB e da base
# de conhecimento JSON, realizando o upload para o bucket Amazon S3 configurado.
# ==============================================================================

set -euo pipefail

TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_DIR="/tmp/erp_helpper_backup_${TIMESTAMP}"
BACKUP_FILE="backup_vector_db_${TIMESTAMP}.tar.gz"
# Bucket padrão: deriva da conta AWS atual e do ENVIRONMENT do .env,
# para não ficar preso à conta de quem escreveu o script.
# (BACKUP_S3_BUCKET, quando definido, tem prioridade — o cron diário
# instalado pelo UserData já passa o bucket certo.)
if [ -z "${BACKUP_S3_BUCKET:-}" ]; then
  _ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || echo "")
  _ENVIRONMENT=$(grep -E '^ENVIRONMENT=' "${APP_DIR:-/home/ubuntu/app}/.env" 2>/dev/null | cut -d= -f2 || echo dev)
  S3_BUCKET="erp-helpper-backups-${_ACCOUNT_ID:-000000000000}-${_ENVIRONMENT:-dev}"
else
  S3_BUCKET="${BACKUP_S3_BUCKET}"
fi
S3_PATH="s3://${S3_BUCKET}/backups/${BACKUP_FILE}"
APP_DIR="${APP_DIR:-/home/ubuntu/app}"

echo "=========================================================="
echo " [BACKUP] Iniciando rotina de backup: $(date)"
echo " [BACKUP] Destino S3: ${S3_PATH}"
echo "=========================================================="

# Criar pasta temporária
mkdir -p "${BACKUP_DIR}"

# Compactar base vetorial ChromaDB e knowledge_base.json
cd "${APP_DIR}"
echo "[1/3] Compactando base vetorial e arquivos de conhecimento..."
tar -czf "${BACKUP_DIR}/${BACKUP_FILE}" \
    base_de_conhecimento_db \
    knowledge_base.json

FILESIZE=$(du -h "${BACKUP_DIR}/${BACKUP_FILE}" | cut -f1)
echo "✅ Arquivo gerado: ${BACKUP_FILE} (${FILESIZE})"

# Enviar para o Amazon S3
echo "[2/3] Enviando arquivo para o Amazon S3..."
if ! command -v aws >/dev/null 2>&1; then
    echo "❌ AWS CLI não encontrado. Instale com: sudo apt-get install -y awscli"
    echo "Backup local preservado em: ${BACKUP_DIR}/${BACKUP_FILE}"
    exit 1
fi
aws s3 cp "${BACKUP_DIR}/${BACKUP_FILE}" "${S3_PATH}"
echo "✅ Upload concluído com sucesso em: ${S3_PATH}"

# Limpeza local de temporários
echo "[3/3] Limpando arquivos temporários locais..."
rm -rf "${BACKUP_DIR}"

echo "=========================================================="
echo " [BACKUP] Processo finalizado com sucesso às $(date)!"
echo "=========================================================="
