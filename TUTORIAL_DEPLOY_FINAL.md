# Tutorial de Implantação — ERP Helpper (AWS Academy)

Guia completo para implantar o ERP Helpper do zero na sua própria conta do
AWS Academy e no seu próprio GitHub. Cada integrante do grupo precisa da
**sua própria cópia** no GitHub e do **seu próprio deploy** na AWS.

> Repositório de referência (público): https://github.com/AndreUSDrei/chatBotAWS1
> Requisitos do professor (obrigatórios): https://glaucotodesco.notion.site/PI-Computa-o-em-Nuvem-3db5d52a81f580b7a6f1daff4b8e1f27

---

## 0. Pré-requisitos

- Conta no GitHub.
- Acesso ao curso **AWS Academy Learner Lab** (login da FATEC).
- Uma chave da OpenAI (para o `/search` funcionar com IA; sem ela, a busca
  degrada para busca por palavra-chave — os códigos de rejeição continuam
  funcionando).
- Conta no n8n Cloud (para o fluxo do chatbot) — só no final.

## 1. GitHub — crie o seu repositório

1. Faça um fork do repositório de referência, **ou** crie um repositório
   público novo com os 37 arquivos do projeto.
2. O repositório **precisa ser público**: o script de implantação da EC2
   clona o código sem login.
3. **Ajuste o template CloudFormation para o seu repositório**: em
   `cloudformation/aws-infrastructure.yaml`, no `UserData` da EC2, troque a
   URL do `git clone` para `https://github.com/Azyrhus/erp-helpper.git`.
4. Nunca versione segredos: o `.env` está no `.gitignore`. O repositório só
   tem o `.env.example`, com placeholders.

## 2. AWS Academy — inicie o laboratório

1. Acesse https://awsacademy.instructure.com/login/canvas e entre no curso
   **AWS Academy Learner Lab**.
2. Clique em **Start Lab** e aguarde o status **Ready**. Clique em **AWS**
   para abrir o console (região **us-east-1 — Norte da Virgínia**).
3. A sessão dura **~4 horas**. Quando ela termina, a EC2 para sozinha —
   nada é apagado e a stack é preservada. Na próxima sessão, a instância
   volta e **o IP público muda**. Orçamento do laboratório: US$ 50.

## 3. CloudFormation — crie a stack (ambiente DEV)

1. No console, abra **CloudFormation → Create stack → With new resources**.
2. Envie o arquivo `cloudformation/aws-infrastructure.yaml` do repositório.
3. Nome da stack: `erp-helpper-stack`.
4. Parâmetros: `EnvironmentName = dev`, `InstanceType = t3.micro`,
   `KeyName = vockey`.
5. Avance até **Submit** e aguarde **CREATE_COMPLETE** (~1 minuto).
6. Na aba **Outputs**, anote: `PublicIP`, `HealthCheckURL`, `SearchAPIURL`,
   `InstanceId` e `BackupS3Bucket`.

A stack cria: Security Group (portas 22/80/443/5000), bucket S3 de backup,
instância EC2 Ubuntu 22.04 (t3.micro, 15 GB) com Docker + o container da API,
e alarme de CPU no CloudWatch (>80% por 10 min).

## 4. Valide a API

1. Abra `http://<IP-DA-EC2>:5000/health` no navegador.
2. Esperado: **HTTP 200** com `{"status": "UP", "database": {"status": "UP",
   "chunks_count": 534}, "environment": "dev", "version": "1.0.0"}`.
3. O `/search` só aceita **POST**; um GET nele retorna **405**, e isso é o
   esperado.

## 5. HTTPS da API — API Gateway (obrigatório)

A API em HTTP direto não atende ao requisito 2 do professor. O caminho que
funciona no Academy é o **API Gateway** (o CloudFront está bloqueado no lab,
não perca tempo com ele; domínio próprio não é obrigatório).

1. No console, abra **API Gateway → Create API → HTTP API → Build**.
2. Nome: `erp-helpper-api`. Em **Configure routes**, crie a rota
   `ANY /{proxy+}`.
3. Crie a integração **HTTP proxy** apontando para
   `http://<IP-DA-EC2>:5000/{proxy}` (use o IP atual da aba Outputs).
4. Stage `$default` com **auto-deploy** ativado.
5. A URL de invocação será
   `https://<ID-DA-API>.execute-api.us-east-1.amazonaws.com`.
6. Teste: `https://<ID-DA-API>.execute-api.us-east-1.amazonaws.com/health`
   deve voltar HTTP 200 com o mesmo JSON do passo 4.

> **Atenção:** quando o IP da EC2 mudar (toda nova sessão), atualize a
> integração do API Gateway com o IP novo. A URL do gateway não muda.

## 6. Frontend — GitHub Pages

1. No repositório, **Settings → Pages → Build and deployment**: Source
   **Deploy from a branch**, Branch **main**, pasta **/** (root). Salve.
2. O site fica em `https://Azyrhus.github.io/erp-helpper/`, já com
   HTTPS.
3. O `index.html` chama só o webhook do n8n (HTTPS); ele nunca fala direto
   com a EC2.

## 7. Chave da OpenAI — coloque no `.env` da EC2

1. Na EC2, abra **EC2 → Instances → Connect → EC2 Instance Connect**.
2. Execute:
   ```bash
   cd /home/ubuntu/app
   nano .env
   ```
3. Preencha `OPENAI_API_KEY=<SUA-CHAVE>` (e `ELEVENLABS_API_KEY`, se usar
   voz). Salve e rode `docker compose restart`.
4. **Nunca** cole a chave no chat nem no GitHub: peça ao seu assistente para
   abrir o caminho seguro (cofre) e informe a chave por lá.

## 8. n8n — aponte o workflow para a API

1. No n8n Cloud, abra o workflow do chatbot.
2. No nó **HTTP Request**, troque a URL para
   `https://<ID-DA-API>.execute-api.us-east-1.amazonaws.com/search`.
3. O webhook do n8n continua o mesmo; o frontend não precisa mudar.

## 9. Backup, restore e logs (já configurados)

- O template instala a AWS CLI e agenda o backup diário às 03:00
  (`scripts/backup_s3.sh` → bucket `erp-helpper-backups-<ACCOUNT>-dev`).
  **Verifique sempre com `crontab -l` na instância**: a primeira versão do
  template instalava o serviço cron mas a entrada não persistia — se o
  crontab estiver vazio, crie a entrada manualmente com
  `crontab -e` (`0 3 * * * /home/ubuntu/app/scripts/backup_s3.sh`).
- Para rodar um backup agora: `bash scripts/backup_s3.sh` na EC2 e confira
  com `aws s3 ls s3://erp-helpper-backups-<ACCOUNT>-dev/backups/`.
- Para testar o restore: `bash scripts/restore_s3.sh` e depois
  `docker compose restart`; valide o `/health` (534 chunks).
- Os logs do container vão para o CloudWatch Logs (driver `awslogs` no
  `docker-compose.yml`, grupo `/aws/ec2/erp-helpper-api`).

## 10. Ambiente PROD (requisito 12 do professor)

O professor exige pelo menos **DEV e PROD**, cada um com URL própria e
recursos separados. Repita o passo 3 com `EnvironmentName = prod` e nome de
stack `erp-helpper-stack-prod`, e repita o passo 5 criando um segundo API
Gateway (`erp-helpper-api-prod`). Documente as duas URLs no README.

## 11. Solução de problemas

| Sintoma | Causa provável / solução |
|---|---|
| `/health` não abre | Sessão do lab expirou ou IP mudou — consulte os Outputs da stack |
| `ERR_CONNECTION_REFUSED` no navegador da nuvem | Limitação de rede dele; teste no seu computador/celular |
| `/search` retorna erro ou vazio | Chave da OpenAI ausente no `.env` (veja o passo 7) |
| CloudFront negado | Bloqueado no Learner Lab — use o API Gateway (passo 5) |
| Alertas vermelhos `codestar-connections` no Academy | Esperado, não é erro |
| `CREATE_FAILED` na stack | Verifique os parâmetros (KeyName `vockey`, região `us-east-1`) |
| Container não sobe após `git pull` | Rode `docker compose up -d --build` e veja `docker compose logs` |

## 12. Checklist final (antes da apresentação)

- [ ] `/health` HTTP 200 nos dois ambientes (DEV e PROD)
- [ ] API com HTTPS via API Gateway (DEV e PROD)
- [ ] Frontend no ar com HTTPS (GitHub Pages)
- [ ] Chave da OpenAI no `.env` das duas EC2s e container reiniciado
- [ ] Nó HTTP Request do n8n apontando para o gateway do PROD
- [ ] Um backup no S3 e um restore testado
- [ ] README com as seções obrigatórias do professor (arquitetura, deploy,
      CI/CD, segurança, monitoramento, backup, escalabilidade, custos)
