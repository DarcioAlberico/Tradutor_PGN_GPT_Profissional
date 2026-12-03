# Consentimento dos provedores adicionais

**Objetivo:** avançar RG-050 com avisos antes de enviar textos aos provedores de modelos e à instância LibreTranslate, sem alterar o consentimento Google já existente.

**Escopo:** avisos por Anthropic, OpenAI e DeepSeek; aviso por endereço LibreTranslate; permitir uma execução ou lembrar a versão; revogar decisões lembradas; manter o endereço LibreTranslate aprovado fixo até o worker. Testar recusas, falhas de armazenamento, troca de endereço e concorrência. O custo é descrito como dependente do provedor; a estimativa de execução existente continua no log.

**Restrições:** não enviar rede em testes; não gravar endereço LibreTranslate em claro na base de consentimento; não registrar chave ou comentário; não inferir que uma instância local seja privada. Mensagens não afirmam política de retenção além de indicar as fontes oficiais. Recusar URL inválida e garantir que uma alteração posterior das configurações não mude o destino já aceito.

1. Testar e implementar política e decisões persistentes separadas por provedor/endereço.
2. Integrar avisos ao início e reprocessamento, com três escolhas e falha segura.
3. Fixar a URL aprovada até o worker; testar troca de configuração.
4. Disponibilizar revogação explícita das decisões lembradas em Configurações.
5. Testar UI e fluxos existentes, atualizar roadmap e executar verificações.
