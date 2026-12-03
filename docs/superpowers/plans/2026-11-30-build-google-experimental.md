# Build sem Google experimental

- Embutir política de build explícita no pacote PyInstaller, com opção de geração para desabilitar os dois motores não oficiais; falhar fechado se o manifesto do build estiver ausente ou inválido.
- Mostrar motores desabilitados no seletor, sem seleção automática alternativa, e verificar novamente tanto ao escolher quanto no worker antes de usar rede.
- Manter execução a partir do código-fonte e builds normais compatíveis; não alterar configurações dos usuários.
- Testar política, seleção, bloqueio no worker e transmissão da opção ao processo de build; registrar que chamadas diretas aos adaptadores não constituem fronteira de segurança.
