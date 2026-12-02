# Atualização automatizada de dependências

**Objetivo:** avançar RG-052 com propostas agrupadas semanais para o lock do uv e ações do GitHub.

**Abordagem:** configurar Dependabot em `.github/dependabot.yml`. Atualizações Python serão limitadas ao lock, preservando a igualdade entre `pyproject.toml` e `requirements.txt`; ações ficam em grupo separado. O CI existente continua responsável por validar as propostas. A geração de PRs depende da ativação e publicação da configuração no repositório.

1. Validar o formato e os ecossistemas na documentação oficial.
2. Criar a configuração, sem alterar dependências instaladas ou versões.
3. Conferir a sintaxe e a integridade dos arquivos declarativos; registrar a limitação no roadmap.
