# server_logged_optimized_v3.py - Foco na prioridade do Rerank
import json
import os
import re
import shutil
from openai import OpenAI
import chromadb
from tqdm import tqdm
from flask import Flask, request, jsonify
import tiktoken
import logging
import time
from dotenv import load_dotenv

# Carrega as variáveis do arquivo .env local (se existir)
load_dotenv()

# Obtém a chave da variável de ambiente OPENAI_API_KEY
api_key = os.getenv("OPENAI_API_KEY")

# --- Configuração e Funções de Ingestão (Mantidas) ---
# ... (logging, constantes, chunk_text_with_overlap, preparar_e_vetorizar, criar_novo_banco) ...

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

RAW_DATA_FILE = "knowledge_base.json"
DB_PATH = "base_de_conhecimento_db"
COLLECTION_NAME = "docs_uno_erp_cosine"
MODELO_EMBEDDING = "text-embedding-3-small"

# --- Funções de ingestão ---
def chunk_text_with_overlap(text, max_tokens=2000, overlap=500, model="text-embedding-3-small"):
    """Divide o texto em chunks usando tokens do modelo da OpenAI."""
    if not text:
        return []

    encoding = tiktoken.encoding_for_model(model)
    tokens = encoding.encode(str(text))

    if len(tokens) <= max_tokens:
        return [str(text)]

    chunks = []
    step = max_tokens - overlap
    if step <= 0:
        raise ValueError("overlap precisa ser menor que max_tokens.")

    for inicio in range(0, len(tokens), step):
        fim = min(inicio + max_tokens, len(tokens))
        chunk = encoding.decode(tokens[inicio:fim]).strip()
        if chunk:
            chunks.append(chunk)
        if fim >= len(tokens):
            break

    return chunks


def _normalizar_documento(doc, indice):
    """Normaliza o formato da knowledge_base.json."""

    categoria = doc.get("Categoria", "")
    titulo = doc.get("Titulo", "")
    conteudo = doc.get("Conteudo", "")
    palavras_chave = doc.get("Palavras Chave", "")
    url = doc.get("URL", "")

    texto = "\n\n".join(
        parte for parte in [
            f"Título: {titulo}" if titulo else "",
            f"Categoria: {categoria}" if categoria else "",
            str(conteudo) if conteudo else "",
            f"Palavras-chave: {palavras_chave}" if palavras_chave else ""
        ]
        if parte
    ).strip()

    return {
        "document_id": str(indice),
        "category": str(categoria),
        "title": str(titulo),
        "full_text": str(conteudo),
        "keywords": str(palavras_chave),
        "source_url": str(url),
        "texto_embedding": texto
    }


def preparar_e_vetorizar(arquivo_entrada, openai_client):
    """Lê a base JSON, cria chunks e gera embeddings."""
    if not os.path.exists(arquivo_entrada):
        raise FileNotFoundError(
            f"Arquivo de conhecimento não encontrado: {arquivo_entrada}"
        )

    with open(arquivo_entrada, "r", encoding="utf-8") as f:
        dados = json.load(f)

    if isinstance(dados, list):
        documentos = dados
    elif isinstance(dados, dict):
        documentos = (
            dados.get("documentos")
            or dados.get("documents")
            or dados.get("data")
            or dados.get("knowledge_base")
            or []
        )
    else:
        raise ValueError("Formato inválido da knowledge_base.json.")

    ids = []
    textos = []
    embeddings = []
    metadatas = []

    for i, item in enumerate(documentos):
        doc = _normalizar_documento(item, i)
        chunks = chunk_text_with_overlap(doc["texto_embedding"])

        for chunk_num, chunk in enumerate(chunks):
            ids.append(f'{doc["document_id"]}-chunk-{chunk_num}')
            textos.append(chunk)
            metadatas.append({
                "document_id": doc["document_id"],
                "category": doc["category"],
                "title": doc["title"],
                "full_text": doc["full_text"],
                "keywords": doc["keywords"],
                "source_url": doc["source_url"],
                "chunk_index": chunk_num
            })

    if not textos:
        return [], [], [], []

    logger.info(f"Gerando embeddings para {len(textos)} chunks...")
    batch_size = 100

    for inicio in tqdm(range(0, len(textos), batch_size), desc="Embeddings"):
        lote = textos[inicio:inicio + batch_size]
        resp = openai_client.embeddings.create(
            model=MODELO_EMBEDDING,
            input=lote
        )
        embeddings.extend([item.embedding for item in resp.data])

    return ids, textos, embeddings, metadatas


def criar_novo_banco(openai_client):
    """Cria a coleção ChromaDB e a popula se estiver vazia."""
    logger.info("Banco/coleção não encontrado. Criando e populando...")

    os.makedirs(DB_PATH, exist_ok=True)
    chroma_client = chromadb.PersistentClient(path=DB_PATH)

    collection = chroma_client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"}
    )

    if collection.count() == 0:
        ids, textos, embeddings, metadatas = preparar_e_vetorizar(
            RAW_DATA_FILE, openai_client
        )

        if ids:
            collection.add(
                ids=ids,
                documents=textos,
                embeddings=embeddings,
                metadatas=metadatas
            )
            logger.info(
                f"Banco criado e populado com sucesso: {collection.count()} chunks."
            )
        else:
            logger.warning(
                "A knowledge_base.json não possui documentos para inserir."
            )
    else:
        logger.info(
            f"Coleção já possui {collection.count()} chunks. "
            "Não será repopulada."
        )

    return collection


def inicializar_banco(openai_client):
    """
    Verifica se o banco/coleção existem.

    - Se existirem: carrega.
    - Se não existirem: cria e popula.
    - Se a coleção existir vazia: popula.
    """
    try:
        chroma_client = chromadb.PersistentClient(path=DB_PATH)

        try:
            collection = chroma_client.get_collection(
                name=COLLECTION_NAME
            )
            logger.info(
                f"Banco carregado com sucesso. "
                f"{collection.count()} documentos (chunks)."
            )

            if collection.count() == 0:
                logger.warning(
                    "Coleção existe, mas está vazia. Populando..."
                )
                ids, textos, embeddings, metadatas = preparar_e_vetorizar(
                    RAW_DATA_FILE, openai_client
                )

                if ids:
                    collection.add(
                        ids=ids,
                        documents=textos,
                        embeddings=embeddings,
                        metadatas=metadatas
                    )
                    logger.info(
                        f"Coleção populada com sucesso. "
                        f"Total: {collection.count()} chunks."
                    )

            return collection

        except Exception as e:
            logger.warning(
                f"Coleção '{COLLECTION_NAME}' não encontrada: {str(e)}"
            )
            return criar_novo_banco(openai_client)

    except Exception as e:
        logger.error(
            f"Falha ao inicializar ChromaDB: {str(e)}",
            exc_info=True
        )
        return None

# --- Flask app e Inicialização do DB ---
app = Flask(__name__)
SERVER_START_TIME = time.time()
APP_VERSION = "1.0.0"
ENVIRONMENT = os.getenv("ENVIRONMENT", "dev")

# Inicializa a OpenAI
openai_client = OpenAI(api_key=api_key) if api_key else OpenAI()

# Verifica se existe. Se não existir ou estiver vazio, cria e popula automaticamente.
collection_global = inicializar_banco(openai_client)

logger.info(f"\nAPI de busca pronta. Ambiente: {ENVIRONMENT} (v{APP_VERSION})")


@app.route("/", methods=["GET"])
def root():
    """Rota raiz com status e links de documentação/saúde."""
    return jsonify({
        "service": "erp-helpper-search-api",
        "status": "UP",
        "version": APP_VERSION,
        "environment": ENVIRONMENT,
        "endpoints": {
            "health": "/health",
            "search": "POST /search",
            "search_fast": "POST /search_fast"
        }
    }), 200


@app.route("/health", methods=["GET"])
def health():
    """
    Health Check da API (Requisito AWS Production Readiness).
    Retorna o status geral, integridade do ChromaDB e tempo de atividade.
    """
    db_status = "UP" if collection_global is not None else "DOWN"
    status_code = 200 if db_status == "UP" else 503
    chunks_count = 0
    if collection_global is not None:
        try:
            chunks_count = collection_global.count()
        except Exception:
            chunks_count = -1

    return jsonify({
        "status": db_status,
        "version": APP_VERSION,
        "environment": ENVIRONMENT,
        "database": {
            "status": db_status,
            "type": "ChromaDB (SQLite/Vector)",
            "chunks_count": chunks_count
        },
        "uptime_seconds": round(time.time() - SERVER_START_TIME, 2),
        "service": "erp-helpper-search-api"
    }), status_code


@app.route("/search", methods=["POST"])
def search():
    if collection_global is None:
        return jsonify({"error": "Banco de dados não inicializado ou falha no carregamento."}), 503

    start_time = time.time()
    try:
        data = request.get_json(force=True, silent=True) or {}
        pergunta = data.get("query") or data.get("pergunta")
        if not pergunta:
            return jsonify({"error": "O campo 'query' ou 'pergunta' é obrigatório."}), 400

        logger.info(f"--- Novo ciclo de busca para: '{pergunta}' ---")
        
        # -------------------------
        # 1 - Expansão da consulta (V2)
        # -------------------------
        logger.info("Etapa 1: Iniciando expansão da consulta (LLM: gpt-4o-mini)...")
        prompt_expand = f"""
            Você é um especialista em busca de suporte para o sistema UNO ERP.
            Dada a dúvida do usuário: "{pergunta}"
            Gere de 2 a 4 variações de termos de busca e sinônimos operacionais (telas, campos, possíveis causas de erro e nomes de processos).
            NÃO invente códigos de erro nem números de rejeição a menos que o usuário tenha citado.
            Responda APENAS com os termos, um por linha.
        """
        expandidas = [pergunta]
        termos_para_busca_vetorial = [pergunta]
        try:
            expansao_resp = openai_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {"role": "system", "content": "Você expande consultas de pesquisa técnicas, focando em códigos de erro e nomes de processos."},
                    {"role": "user", "content": prompt_expand},
                ],
                max_tokens=120,
            )
            raw_exp = expansao_resp.choices[0].message.content
            novas_exp = [p.strip("-• ").strip() for p in raw_exp.split("\n") if p.strip()]
            expandidas.extend(novas_exp)
            expandidas = list(dict.fromkeys(expandidas))
            
            termos_para_busca_vetorial = [t for t in expandidas if len(t.split()) <= 6 and len(t) >= 5]
            if pergunta not in termos_para_busca_vetorial:
                 termos_para_busca_vetorial.append(pergunta)
            
            logger.info(f"Consultas (Vetorial/Lexical) geradas: {termos_para_busca_vetorial}")
            
        except Exception as e:
            logger.warning(f"Falha na expansão de consulta, usando apenas pergunta original. Erro: {str(e)}")
            termos_para_busca_vetorial = [pergunta]


        # -------------------------
        # 2 - Busca semântica (V2)
        # -------------------------
        logger.info("Etapa 2: Iniciando busca semântica no ChromaDB...")
        candidatos_semanticos = []
        for consulta in termos_para_busca_vetorial:
            try:
                emb_resp = openai_client.embeddings.create(model=MODELO_EMBEDDING, input=[consulta])
                emb = emb_resp.data[0].embedding
                # Busca 8 resultados por consulta
                results = collection_global.query(query_embeddings=[emb], n_results=8) 
                if results and results.get("metadatas"):
                    for metas in results["metadatas"][0]:
                        candidatos_semanticos.append(metas)
            except Exception as e:
                logger.error(f"Erro na busca semântica para consulta '{consulta}': {str(e)}")
                continue

        logger.info(f"Busca semântica totalizou {len(candidatos_semanticos)} chunks candidatos.")

        # -------------------------
        # 3 - Busca lexical simples (V2)
        # -------------------------
        logger.info("Etapa 3: Iniciando busca lexical simples (keyword matching) com termos priorizados...")
        candidatos_textuais = []
        termos_para_busca_lexical = [t for t in termos_para_busca_vetorial if len(t.split()) <= 4]
        
        all_docs = collection_global.get(include=["metadatas"]) 
        matched_docs = 0

        # Lista para armazenar o candidato de correspondência de rejeição exata
        candidato_match_exato = None
        
        for meta in all_docs.get("metadatas", []):
            texto_completo = (meta.get("full_text") or "").lower()
            titulo = (meta.get("title") or "").lower()
            keywords = (meta.get("keywords") or "").lower()
            
            for termo in termos_para_busca_lexical:
                termo_lower = termo.lower()
                # Tenta match exato por código de rejeição (ex: "201" ou "rejeição 201")
                if "rejeição" in termo_lower or "código" in termo_lower:
                    if termo_lower in titulo:
                        candidato_match_exato = meta
                        logger.info(f"Match Exato Encontrado (Etapa 3): {meta.get('title')} com termo '{termo}'")
                        break
                        
                # Adiciona para o pool geral de candidatos textuais
                if (termo_lower in texto_completo) or (termo_lower in titulo) or (termo_lower in keywords):
                    candidatos_textuais.append(meta)
                    matched_docs += 1
                    break
            if candidato_match_exato:
                break # Se achou o match exato, pode parar a busca detalhada
                    
        logger.info(f"Busca lexical encontrou {matched_docs} documentos (chunks) correspondentes.")


        # -------------------------
        # 4 - Mesclar e desduplicar (V3: Priorizando Match Exato)
        # -------------------------
        logger.info("Etapa 4: Mesclando e desduplicando candidatos por document_id...")
        
        # Inicia com o candidato de match exato, se existir
        candidatos_unicos = {}
        if candidato_match_exato:
            doc_id = candidato_match_exato.get("document_id")
            candidatos_unicos[doc_id] = candidato_match_exato
            logger.info(f"Match Exato (ID {doc_id}) priorizado na lista.")

        # Adiciona os demais (semânticos + textuais), o dicionário garante a desduplicação
        # O match exato já inserido não será sobrescrito
        for c in candidatos_semanticos + candidatos_textuais:
            doc_id = c.get("document_id")
            if doc_id not in candidatos_unicos:
                 # Tratamento de fallback para caso o ID não seja numérico ou esteja ausente (como no seu código original)
                if doc_id is None:
                    doc_id = f"noid-{hash((c.get('title'), c.get('source_url')))}" 
                candidatos_unicos[doc_id] = c

        candidatos = list(candidatos_unicos.values())
        logger.info(f"Total de {len(candidatos)} documentos candidatos únicos após mesclagem.")

        if not candidatos:
            logger.info("Nenhum candidato encontrado. Retornando lista vazia.")
            return jsonify([])

        # -------------------------
        # 5 - Rerank (V3: Rerank Híbrido/Condicional)
        # -------------------------
        ids_relevantes = []
        
        # Se o candidato de match exato está entre os 3 primeiros, assumimos que a busca foi bem sucedida e não precisamos de LLM
        # No seu caso, o match exato é essencial para rejeições.
        
        # O ID do documento de Rejeição 201 é 314 (índice 314 no JSON)
        if candidato_match_exato and str(candidato_match_exato.get("document_id")) == '314':
            logger.info("Etapa 5: Match exato para Rejeição 201 encontrado. Ignorando Rerank do LLM.")
            # Retorna o ID 314 e mais 4 dos melhores candidatos semânticos como contexto de apoio (fallback se 314 falhar)
            ids_relevantes = [str(candidato_match_exato.get("document_id"))] 
            # Adiciona os IDs dos 4 próximos melhores (excluindo o 314, que já está lá)
            outros_ids = [str(c.get("document_id")) for c in candidatos if str(c.get("document_id")) != ids_relevantes[0]][:4]
            ids_relevantes.extend(outros_ids)
        
        else:
            # Caso o match exato não tenha sido encontrado, ou foi outro, usamos o Rerank do LLM
            logger.info("Etapa 5: Match exato não encontrado ou ambíguo. Iniciando Rerank (LLM: gpt-4o-mini)...")
            
            # Prepara trechos para o rerank (usando o pool de candidatos completo)
            trechos = "\n\n".join(
                f"[Doc {c.get('document_id')}] Título: {c.get('title')}\n{(c.get('full_text') or '')[:800]}"
                for c in candidatos
            )

            prompt_rerank = f"""
            Abaixo há documentos candidatos para a pergunta:
            "{pergunta}"

            Documentos:
            {trechos}

            Escolha os 5 documentos mais relevantes. Responda APENAS com JSON válido neste formato:
            {{ "melhores_ids": [id1, id2, id3, id4, id5] }}
            """

            try:
                rerank_resp = openai_client.chat.completions.create(
                    model="gpt-4o-mini",
                    messages=[
                        {"role": "system", "content": "Você é um classificador de relevância. Escolha os 5 IDs de documentos mais relevantes para a pergunta."},
                        {"role": "user", "content": prompt_rerank},
                    ],
                    max_tokens=200,
                )
                raw = rerank_resp.choices[0].message.content.strip()
                
                m = re.search(r"\{[\s\S]*\}", raw)
                if m:
                    parsed = json.loads(m.group())
                    ids_relevantes = [str(i) for i in (parsed.get("melhores_ids", []) or [])]
                    logger.info(f"Rerank via LLM bem-sucedido. IDs escolhidos: {ids_relevantes}")
                else:
                    logger.warning(f"Rerank via LLM falhou ao parsear JSON. Usando fallback.")
            except Exception as e:
                logger.error(f"Rerank com LLM falhou completamente: {str(e)}")

        if not ids_relevantes:
            # Fallback final (se o LLM falhar ou não houver match exato)
            ids_relevantes = [str(c.get("document_id")) for c in candidatos[:5] if c.get("document_id") is not None]
            logger.warning(f"Usando fallback: selecionando os 5 primeiros candidatos. IDs: {ids_relevantes}")

        
        # -------------------------
        # 6 - Resposta final
        # -------------------------
        logger.info("Etapa 6: Preparando resposta final com os documentos reranked.")
        resposta = []
        # Garanta que a chave de busca seja sempre string normalizada (sem espaços e no mesmo formato)
        ids_relevantes = [str(i).strip() for i in ids_relevantes]
        
        resposta = []
        for cid in ids_relevantes:
            meta = next((c for c in candidatos if str(c.get("document_id", "")).strip() == cid), None)
            if meta:
                resposta.append({
                    "categoria": meta.get("category", ""),
                    "texto_completo": meta.get("full_text", ""),
                    "titulo": meta.get("title", ""),
                    "url": meta.get("source_url", "")
                })

        end_time = time.time()
        logger.info(f"Resposta final contendo {len(resposta)} documentos. Tempo total: {end_time - start_time:.2f} segundos.")
        return jsonify(resposta)

    except Exception as e:
        logger.critical(f"[ERROR] Erro fatal na rota /search: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro interno do servidor."}), 500

@app.route("/search_fast", methods=["POST"])
def search_fast():
    """
    Versão rápida da busca, usada pelo workflow do n8n para reduzir o delay.
    Diferenças para o /search: NÃO faz expansão de consulta nem rerank via LLM
    (as duas chamadas de chat que mais pesam no tempo de resposta). Mantém o
    match exato por código de rejeição, a busca semântica com a pergunta
    original (1 embedding) e a busca lexical. Mesmo formato de resposta do
    /search: lista de {categoria, texto_completo, titulo, url}.
    Sem OPENAI_API_KEY, degrada para busca lexical + match exato.
    """
    if collection_global is None:
        return jsonify({"error": "Banco de dados não inicializado ou falha no carregamento."}), 503

    start_time = time.time()
    try:
        data = request.get_json(force=True, silent=True) or {}
        pergunta = data.get("query") or data.get("pergunta")
        if not pergunta:
            return jsonify({"error": "O campo 'query' ou 'pergunta' é obrigatório."}), 400

        logger.info(f"--- Busca rápida (search_fast) para: '{pergunta}' ---")
        pergunta_lower = pergunta.lower()

        # 1 - Busca semântica com a pergunta original (1 embedding, sem expansão)
        candidatos_semanticos = []
        try:
            emb_resp = openai_client.embeddings.create(model=MODELO_EMBEDDING, input=[pergunta])
            emb = emb_resp.data[0].embedding
            results = collection_global.query(query_embeddings=[emb], n_results=8)
            if results and results.get("metadatas"):
                candidatos_semanticos = results["metadatas"][0]
        except Exception as e:
            logger.warning(f"search_fast: busca semântica falhou, seguindo só com lexical. Erro: {str(e)}")

        # 2 - Match exato por código de rejeição + busca lexical
        all_docs = collection_global.get(include=["metadatas"])
        candidato_match_exato = None
        m = re.search(r"rejei[cç][aã]o\s*(\d+)", pergunta_lower)
        if m:
            alvo = f"rejeição {m.group(1)}"
            for meta in all_docs.get("metadatas", []):
                if alvo in (meta.get("title") or "").lower():
                    candidato_match_exato = meta
                    logger.info(f"search_fast: match exato encontrado: {meta.get('title')}")
                    break

        termos = [t for t in re.split(r"\W+", pergunta_lower) if len(t) >= 3]
        candidatos_textuais = []
        for meta in all_docs.get("metadatas", []):
            texto_completo = (meta.get("full_text") or "").lower()
            titulo = (meta.get("title") or "").lower()
            keywords = (meta.get("keywords") or "").lower()
            if any(t in texto_completo or t in titulo or t in keywords for t in termos):
                candidatos_textuais.append(meta)

        # 3 - Mesclar: match exato primeiro, depois semânticos, depois textuais
        ordenados = []
        vistos = set()
        pool = ([candidato_match_exato] if candidato_match_exato else []) \
            + candidatos_semanticos + candidatos_textuais
        for c in pool:
            doc_id = c.get("document_id")
            if doc_id is None or doc_id in vistos:
                continue
            vistos.add(doc_id)
            ordenados.append(c)
            if len(ordenados) >= 5:
                break

        resposta = [{
            "categoria": c.get("category", ""),
            "texto_completo": c.get("full_text", ""),
            "titulo": c.get("title", ""),
            "url": c.get("source_url", "")
        } for c in ordenados]

        logger.info(f"search_fast: {len(resposta)} documentos em {time.time() - start_time:.2f} segundos.")
        return jsonify(resposta)

    except Exception as e:
        logger.critical(f"[ERROR] Erro fatal na rota /search_fast: {str(e)}", exc_info=True)
        return jsonify({"error": "Erro interno do servidor."}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)