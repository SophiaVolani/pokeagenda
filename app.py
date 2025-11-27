"""
PokeAgenda - Sistema de Gerenciamento de Pokémons
Arquivo principal da aplicação Flask
"""

from flask import Flask, render_template, request, jsonify, redirect, url_for, session
import sqlite3
import requests
from datetime import datetime
import os
import threading
import time
import json
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

app = Flask(__name__)
app.secret_key = 'pokeagenda'

# Configuração do banco de dados
DATABASE = 'pokeagenda.db'

def get_db_connection():
    """Estabelece conexão com o banco de dados SQLite"""
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Inicializa o banco de dados com as tabelas necessárias"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Tabela de Tipos
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Tipo (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT UNIQUE NOT NULL
        )
    ''')
    
    # Tabela de Treinador
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Treinador (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            cpf TEXT UNIQUE NOT NULL,
            foto TEXT,
            cidade TEXT
        )
    ''')
    
    # Tabela de Pokemon
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Pokemon (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            numero_pokedex INTEGER NOT NULL,
            tipo_primario TEXT,
            tipo_secundario TEXT,
            imagem_url TEXT,
            altura REAL,
            peso REAL,
            habilidades TEXT,
            evolucao TEXT
        )
    ''')
    
    # Tabela de relacionamento Treinador_Pokemon
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS Treinador_Pokemon (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            treinador_id INTEGER NOT NULL,
            pokemon_id INTEGER NOT NULL,
            local TEXT NOT NULL CHECK(local IN ('time', 'box')),
            apelido TEXT,
            FOREIGN KEY (treinador_id) REFERENCES Treinador(id),
            FOREIGN KEY (pokemon_id) REFERENCES Pokemon(id)
        )
    ''')
    
    # Tabela de cache para respostas da PokéAPI (simples)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ApiCache (
            key TEXT PRIMARY KEY,
            response TEXT NOT NULL,
            timestamp INTEGER NOT NULL
        )
    ''')
    
    # Inserir tipos básicos de Pokémon
    tipos_pokemon = [
        'normal', 'fire', 'water', 'electric', 'grass', 'ice',
        'fighting', 'poison', 'ground', 'flying', 'psychic', 'bug',
        'rock', 'ghost', 'dragon', 'dark', 'steel', 'fairy'
    ]
    
    for tipo in tipos_pokemon:
        cursor.execute('INSERT OR IGNORE INTO Tipo (nome) VALUES (?)', (tipo,))
    
    # Criar treinador padrão se não existir
    cursor.execute('SELECT COUNT(*) as count FROM Treinador')
    if cursor.fetchone()['count'] == 0:
        cursor.execute('''
            INSERT INTO Treinador (nome, email, cpf, foto, cidade)
            VALUES (?, ?, ?, ?, ?)
        ''', ('Ash Ketchum', 'ash@pokemon.com', '123.456.789-00', 
              'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/25.png',
              'Pallet Town'))
    
    conn.commit()
    conn.close()

# criar sessão global com política de retry para evitar falhas temporárias
session = requests.Session()
_retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
adapter = HTTPAdapter(max_retries=_retries)
session.mount('https://', adapter)
session.mount('http://', adapter)

def safe_get(url, timeout=10):
    """Helper seguro para requests com timeout + session + tratamento de exceções."""
    headers = {'User-Agent': 'PokeAgenda/1.0 (+https://example.com)'}
    try:
        return session.get(url, timeout=timeout, headers=headers)
    except requests.RequestException as e:
        print(f"safe_get falhou para {url}: {e}")
        return None

def get_cache(key, max_age_seconds=86400):
    """Retorna objeto Python se cache válido existir, caso contrário None."""
    try:
        conn = get_db_connection()
        row = conn.execute('SELECT response, timestamp FROM ApiCache WHERE key = ?', (key,)).fetchone()
        conn.close()
        if not row:
            return None
        resp_text = row['response']
        ts = row['timestamp']
        if int(time.time()) - ts > max_age_seconds:
            return None
        return json.loads(resp_text)
    except Exception as e:
        print('Erro ao ler cache:', e)
        return None

def set_cache(key, obj):
    """Armazena objeto Python serializado em cache (substitui se já existir)."""
    try:
        conn = get_db_connection()
        now = int(time.time())
        resp_text = json.dumps(obj, ensure_ascii=False)
        conn.execute('REPLACE INTO ApiCache (key, response, timestamp) VALUES (?, ?, ?)', (key, resp_text, now))
        conn.commit()
        conn.close()
    except Exception as e:
        print('Erro ao gravar cache:', e)
        return None

def popular_pokemons_iniciais():
    """Popula o banco com 25 Pokémons iniciais usando a PokéAPI"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Verificar se já existem Pokémons cadastrados
    cursor.execute('SELECT COUNT(*) as count FROM Pokemon')
    if cursor.fetchone()['count'] > 0:
        conn.close()
        return
    
    # Lista de IDs de Pokémons populares para cadastrar
    pokemon_ids = [1, 4, 7, 25, 39, 54, 58, 63, 94, 100, 104, 133, 147, 150, 
                   151, 152, 155, 158, 172, 175, 179, 246, 249, 250, 493]
    
    for pokemon_id in pokemon_ids:
        try:
            # Buscar dados da PokéAPI com timeout
            response = safe_get(f'https://pokeapi.co/api/v2/pokemon/{pokemon_id}')
            if not response or response.status_code != 200:
                print(f"Ignorando Pokémon {pokemon_id} (request falhou)")
                continue
            data = response.json()
            
            # Extrair informações
            nome = data['name'].capitalize()
            numero = data['id']
            tipos = data['types']
            tipo_primario = tipos[0]['type']['name']
            tipo_secundario = tipos[1]['type']['name'] if len(tipos) > 1 else None
            imagem = data['sprites']['other']['official-artwork']['front_default']
            altura = data['height'] / 10  # Converter para metros
            peso = data['weight'] / 10  # Converter para kg
            habilidades = ', '.join([h['ability']['name'] for h in data['abilities'][:3]])
            
            # Buscar evolução (com safe_get)
            species_resp = safe_get(data['species']['url'])
            evolucao = None
            if species_resp and species_resp.status_code == 200:
                species_data = species_resp.json()
                chain_resp = safe_get(species_data['evolution_chain']['url'])
                if chain_resp and chain_resp.status_code == 200:
                    evo_data = chain_resp.json()
                    chain = evo_data.get('chain', {})
                    if chain.get('evolves_to'):
                        evolucao = chain['evolves_to'][0]['species']['name'].capitalize()
            
            # Inserir no banco
            cursor.execute('''
                INSERT INTO Pokemon (nome, numero_pokedex, tipo_primario, tipo_secundario,
                                   imagem_url, altura, peso, habilidades, evolucao)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (nome, numero, tipo_primario, tipo_secundario, imagem, altura, peso, 
                  habilidades, evolucao))
            
            print(f"Pokémon {nome} cadastrado com sucesso!")
            
        except Exception as e:
            print(f"Erro ao cadastrar Pokémon {pokemon_id}: {e}")
            continue
    
    conn.commit()
    conn.close()

@app.route('/')
def index():
    """Página inicial - Perfil do Treinador"""
    conn = get_db_connection()
    
    # Buscar dados do treinador (usando o primeiro treinador como padrão)
    treinador = conn.execute('SELECT * FROM Treinador LIMIT 1').fetchone()
    
    # Buscar Pokémons do time
    pokemons_time = conn.execute('''
        SELECT p.*, tp.apelido, tp.id as rel_id
        FROM Pokemon p
        JOIN Treinador_Pokemon tp ON p.id = tp.pokemon_id
        WHERE tp.treinador_id = ? AND tp.local = 'time'
        ORDER BY tp.id
        LIMIT 6
    ''', (treinador['id'],)).fetchall()
    
    conn.close()
    return render_template('index.html', treinador=treinador, pokemons_time=pokemons_time)

@app.route('/perfil')
def perfil():
    """Página de perfil do treinador"""
    conn = get_db_connection()
    treinador = conn.execute('SELECT * FROM Treinador LIMIT 1').fetchone()
    conn.close()
    return render_template('perfil.html', treinador=treinador)

@app.route('/editar-perfil', methods=['POST'])
def editar_perfil():
    """Edita dados do treinador"""
    nome = request.form.get('nome')
    email = request.form.get('email')
    cidade = request.form.get('cidade')
    foto = request.form.get('foto')
    
    conn = get_db_connection()
    conn.execute('''
        UPDATE Treinador 
        SET nome = ?, email = ?, cidade = ?, foto = ?
        WHERE id = 1
    ''', (nome, email, cidade, foto))
    conn.commit()
    conn.close()
    
    return redirect(url_for('perfil'))

@app.route('/pokedex')
def pokedex():
    """Página de consulta de Pokémons"""
    return render_template('pokedex.html')

@app.route('/api/buscar-pokemon', methods=['GET'])
def buscar_pokemon():
    """API para buscar Pokémon por nome ou número (usa cache local)."""
    query = request.args.get('q', '').strip().lower()
    
    if not query:
        return jsonify({'error': 'Parâmetro de busca não fornecido'}), 400

    cache_key = f'pokemon:{query}'
    # Tenta cache primeiro (reduz chamadas externas)
    cached = get_cache(cache_key)
    if cached:
        return jsonify(cached)

    try:
        response = safe_get(f'https://pokeapi.co/api/v2/pokemon/{query}')
        
        # Se safe_get retornou None -> PokéAPI indisponível / timeouts
        if response is None:
            return jsonify({'error': 'Serviço externo (PokéAPI) indisponível, tente novamente mais tarde'}), 503
        
        if response.status_code == 200:
            data = response.json()
            
            # Extrair informações principais
            pokemon_info = {
                'nome': data.get('name', '').capitalize(),
                'numero': data.get('id'),
                'tipos': [t['type']['name'] for t in data.get('types', [])],
                'imagem': data.get('sprites', {}).get('other', {}).get('official-artwork', {}).get('front_default'),
                'altura': (data.get('height') or 0) / 10,
                'peso': (data.get('weight') or 0) / 10,
                'habilidades': [h['ability']['name'] for h in data.get('abilities', [])]
            }
            
            # Buscar evolução usando safe_get e tratar ausência/gracefully
            evolucoes = []
            species_url = data.get('species', {}).get('url')
            if species_url:
                species_resp = safe_get(species_url)
                if species_resp and species_resp.status_code == 200:
                    species_data = species_resp.json()
                    evo_chain_url = species_data.get('evolution_chain', {}).get('url')
                    if evo_chain_url:
                        chain_resp = safe_get(evo_chain_url)
                        if chain_resp and chain_resp.status_code == 200:
                            evo_data = chain_resp.json()
                            chain = evo_data.get('chain', {})
                            # percorrer cadeia evolutiva de forma segura
                            current = chain
                            while current:
                                species = current.get('species', {}).get('name')
                                if species:
                                    evolucoes.append(species.capitalize())
                                evolves_to = current.get('evolves_to') or []
                                current = evolves_to[0] if len(evolves_to) > 0 else None
            
            pokemon_info['evolucoes'] = evolucoes or []
            # Armazena no cache para próximas requisições
            try:
                set_cache(cache_key, pokemon_info)
            except Exception:
                pass
            return jsonify(pokemon_info)
        elif response.status_code == 404:
            return jsonify({'error': 'Pokémon não encontrado'}), 404
        else:
            # Erro inesperado da PokéAPI
            return jsonify({'error': 'Erro ao consultar PokéAPI'}), 502
            
    except Exception as e:
        print('Erro em /api/buscar-pokemon:', e)
        return jsonify({'error': 'Erro interno ao buscar Pokémon'}), 500

@app.route('/meu-time')
def meu_time():
    """Página de gerenciamento do time e box"""
    conn = get_db_connection()
    treinador = conn.execute('SELECT * FROM Treinador LIMIT 1').fetchone()
    
    # Buscar Pokémons do time
    pokemons_time = conn.execute('''
        SELECT p.*, tp.apelido, tp.id as rel_id, tp.local
        FROM Pokemon p
        JOIN Treinador_Pokemon tp ON p.id = tp.pokemon_id
        WHERE tp.treinador_id = ? AND tp.local = 'time'
        ORDER BY tp.id
    ''', (treinador['id'],)).fetchall()
    
    # Buscar Pokémons do box
    pokemons_box = conn.execute('''
        SELECT p.*, tp.apelido, tp.id as rel_id, tp.local
        FROM Pokemon p
        JOIN Treinador_Pokemon tp ON p.id = tp.pokemon_id
        WHERE tp.treinador_id = ? AND tp.local = 'box'
        ORDER BY tp.id
    ''', (treinador['id'],)).fetchall()
    
    # Buscar todos os Pokémons disponíveis
    todos_pokemons = conn.execute('SELECT * FROM Pokemon ORDER BY numero_pokedex').fetchall()
    
    conn.close()
    return render_template('meu_time.html', 
                         pokemons_time=pokemons_time,
                         pokemons_box=pokemons_box,
                         todos_pokemons=todos_pokemons)

@app.route('/api/adicionar-pokemon', methods=['POST'])
def adicionar_pokemon():
    """Adiciona Pokémon ao time ou box"""
    pokemon_id = request.json.get('pokemon_id')
    apelido = request.json.get('apelido', '')
    
    conn = get_db_connection()
    treinador = conn.execute('SELECT * FROM Treinador LIMIT 1').fetchone()
    
    # Verificar quantos Pokémons já estão no time
    count = conn.execute('''
        SELECT COUNT(*) as total FROM Treinador_Pokemon 
        WHERE treinador_id = ? AND local = 'time'
    ''', (treinador['id'],)).fetchone()['total']
    
    # Definir local (time ou box)
    local = 'time' if count < 6 else 'box'
    
    # Adicionar Pokémon
    conn.execute('''
        INSERT INTO Treinador_Pokemon (treinador_id, pokemon_id, local, apelido)
        VALUES (?, ?, ?, ?)
    ''', (treinador['id'], pokemon_id, local, apelido))
    
    conn.commit()
    conn.close()
    
    return jsonify({'success': True, 'local': local})

@app.route('/api/remover-pokemon', methods=['POST'])
def remover_pokemon():
    """Remove Pokémon do time ou box"""
    rel_id = request.json.get('rel_id')
    
    conn = get_db_connection()
    conn.execute('DELETE FROM Treinador_Pokemon WHERE id = ?', (rel_id,))
    conn.commit()
    conn.close()
    
    return jsonify({'success': True})

@app.route('/api/trocar-pokemon', methods=['POST'])
def trocar_pokemon():
    """Troca Pokémon entre time e box"""
    rel_id1 = request.json.get('rel_id1')  # ID do Pokémon no time
    rel_id2 = request.json.get('rel_id2')  # ID do Pokémon no box
    
    conn = get_db_connection()
    
    # Trocar locais
    conn.execute("UPDATE Treinador_Pokemon SET local = 'box' WHERE id = ?", (rel_id1,))
    conn.execute("UPDATE Treinador_Pokemon SET local = 'time' WHERE id = ?", (rel_id2,))
    
    conn.commit()
    conn.close()
    
    return jsonify({'success': True})

def _run_populate_background():
    try:
        popular_pokemons_iniciais()
    except Exception as e:
        print('Aviso: erro ao popular pokémons (background):', e)

if __name__ == '__main__':
    # Inicializar banco de dados
    init_db()

    # Se SKIP_POPULATE não estiver definido, execute a populacao em background
    if not os.environ.get('SKIP_POPULATE'):
        print('Iniciando popular_pokemons_iniciais() em background (não bloqueante)')
        t = threading.Thread(target=_run_populate_background, daemon=True)
        t.start()
    else:
        print('SKIP_POPULATE=1 detectado: pulando popular_pokemons_iniciais()')

    # Rodar aplicação sem reloader para evitar múltiplas threads no modo debug
    app.run(debug=True, port=5000, use_reloader=False)