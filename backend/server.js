
const express = require("express");
const cors = require("cors");
const fs = require("fs");
const path = require("path");

const app = express();
const PORT = process.env.PORT || 3000;
const frontendDir = path.join(__dirname, "..", "frontend");

app.use(cors());
app.use(express.json());
app.use(express.static(frontendDir));

const dataDir = path.join(__dirname, "data");
const dataFile = path.join(dataDir, "progresso.json");

if (!fs.existsSync(dataDir)) {
  fs.mkdirSync(dataDir, { recursive: true });
}

if (!fs.existsSync(dataFile)) {
  fs.writeFileSync(
    dataFile,
    JSON.stringify({
      progresso: {},
      configuracoes: {
        som: true
      }
    }, null, 2)
  );
}

function lerDados() {
  return JSON.parse(fs.readFileSync(dataFile, "utf8"));
}

function salvarDados(dados) {
  fs.writeFileSync(dataFile, JSON.stringify(dados, null, 2));
}

app.get("/", (req, res) => {
  res.sendFile(path.join(frontendDir, "frontend.index.html"));
});

// Teste do servidor
app.get("/api", (req, res) => {
  res.json({
    sistema: "Clubinho da Maya",
    status: "online",
    mensagem: "Bem-vindo ao Clubinho!"
  });
});

// Consultar progresso
app.get("/api/progresso", (req, res) => {
  res.json(lerDados().progresso);
});

// Salvar progresso de um jogo
app.post("/api/progresso", (req, res) => {
  const { jogo, pontos } = req.body;

  if (
    typeof jogo !== "string" ||
    jogo.length < 1 ||
    jogo.length > 40 ||
    typeof pontos !== "number" ||
    !Number.isFinite(pontos) ||
    pontos < 0 ||
    pontos > 1000000
  ) {
    return res.status(400).json({
      erro: "Dados inválidos."
    });
  }

  const dados = lerDados();

  dados.progresso[jogo] = {
    pontos: (dados.progresso[jogo]?.pontos || 0) + pontos,
    ultimaAtualizacao: new Date().toISOString()
  };

  salvarDados(dados);

  res.json({
    mensagem: "Progresso salvo!",
    progresso: dados.progresso[jogo]
  });
});

// Consultar configurações
app.get("/api/configuracoes", (req, res) => {
  res.json(lerDados().configuracoes);
});

// Atualizar configurações
app.put("/api/configuracoes", (req, res) => {
  const { som } = req.body;

  if (typeof som !== "boolean") {
    return res.status(400).json({
      erro: "Configuração inválida."
    });
  }

  const dados = lerDados();
  dados.configuracoes.som = som;
  salvarDados(dados);

  res.json({
    mensagem: "Configurações atualizadas!",
    configuracoes: dados.configuracoes
  });
});

app.use("/api", (req, res) => {
  res.status(404).json({
    erro: "Rota da API não encontrada."
  });
});

if (require.main === module) {
  app.listen(PORT, () => {
    console.log("--------------------------------");
    console.log(" CLUBINHO DA MAYA");
    console.log("--------------------------------");
    console.log(`Servidor: http://localhost:${PORT}`);
    console.log("Status: ONLINE");
  });
}

module.exports = app;
