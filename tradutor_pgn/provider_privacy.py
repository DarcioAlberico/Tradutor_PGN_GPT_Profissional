"""Descrição dos dados enviados e identidade versionada do consentimento."""

from dataclasses import dataclass
import hashlib

from .libre_translation import validate_url


NOTICE_VERSION = 1
PROVIDER_ENDPOINTS = {
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
}
_LLM_POLICIES = {
    "anthropic": ("Claude (Anthropic)", PROVIDER_ENDPOINTS["anthropic"], "https://www.anthropic.com/legal"),
    "openai": ("OpenAI", PROVIDER_ENDPOINTS["openai"], "https://developers.openai.com/api/docs/guides/your-data"),
    "deepseek": ("DeepSeek", PROVIDER_ENDPOINTS["deepseek"], "https://cdn.deepseek.com/policies/en-US/deepseek-open-platform-terms-of-service.html"),
}


@dataclass(frozen=True)
class PrivacyNotice:
    key: str
    endpoint: str
    policy_url: str | None
    message: str


def _google_cloud_notice(_endpoint):
    from .google_cloud_translation import ENDPOINT, POLICY_URL
    return PrivacyNotice(
        "privacy-v1:google-cloud", ENDPOINT, POLICY_URL,
        f"O Google Cloud Translation ({ENDPOINT}) receberá os comentários a traduzir e os "
        "idiomas selecionados, sem contexto de lances nem regras do glossário. A API oficial "
        "é cobrada por caractere na conta do Google Cloud dona da chave, conforme os termos "
        f"e a política de dados do serviço: {POLICY_URL}",
    )


def _libretranslate_notice(endpoint):
    endpoint = validate_url(endpoint)
    identity = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    return PrivacyNotice(
        f"privacy-v1:libretranslate:{identity}", endpoint, None,
        f"A instância {endpoint} receberá os comentários e os idiomas selecionados. "
        "A instância pode ser local ou remota; sua política e custo dependem do operador. "
        "Uma chave configurada também é enviada à instância."
        + (" Este endereço usa HTTP: comentários e chave trafegam sem criptografia."
           if endpoint.lower().startswith("http://") else ""),
    )


def _local_cli_notice(endpoint):
    # O consentimento vale para o PROGRAMA: trocar `lms` por outro comando
    # pergunta de novo; trocar so o modelo, nao.
    from .local_cli import CommandError, executable_name, split_command
    try:
        programa = executable_name(split_command(endpoint or "", "modelo"))
    except CommandError as exc:
        raise ValueError(str(exc)) from exc
    identity = hashlib.sha256(programa.encode("utf-8")).hexdigest()
    return PrivacyNotice(
        f"privacy-v1:local_cli:{identity}", programa, None,
        f"O programa '{programa}' receberá, pela entrada padrão, os comentários a traduzir, "
        "os idiomas, trechos de contexto dos lances, todas as regras automáticas do "
        "glossário para o par de idiomas e as sugestões do glossário que coincidam com o "
        "lote. Se ele roda o modelo neste computador (LM Studio, Ollama), nada sai da "
        "máquina; se for o cliente de um serviço na nuvem, os dados vão para esse serviço, "
        "conforme os termos dele.",
    )


def _local_server_notice(endpoint):
    # O consentimento vale para o ENDERECO: trocar de programa (outra
    # porta) ou de maquina pergunta de novo; trocar so o modelo, nao.
    from .local_server import ServerError, is_local, normalize_url
    try:
        endpoint = normalize_url(endpoint or "")
    except ServerError as exc:
        raise ValueError(str(exc)) from exc
    identity = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    if is_local(endpoint):
        onde = ("O servidor está neste computador: se o programa roda o modelo aqui "
                "(LM Studio, Ollama, Jan, GPT4All), nada sai da máquina.")
    else:
        onde = ("ATENÇÃO: este endereço NÃO é deste computador — os dados vão pela rede "
                "até essa máquina, e a política é a de quem a opera.")
        if endpoint.lower().startswith("http://"):
            onde += " O endereço usa HTTP: o texto trafega sem criptografia."
    return PrivacyNotice(
        f"privacy-v1:local_server:{identity}", endpoint, None,
        f"O servidor {endpoint} receberá os comentários a traduzir, os idiomas, trechos de "
        "contexto dos lances, todas as regras automáticas do glossário para o par de "
        f"idiomas e as sugestões do glossário que coincidam com o lote. {onde}",
    )


_NOTICES = {
    "google-cloud": _google_cloud_notice,
    "libretranslate": _libretranslate_notice,
    "local_cli": _local_cli_notice,
    "local_server": _local_server_notice,
}


def notice_for(provider, endpoint=None):
    if provider in _NOTICES:
        return _NOTICES[provider](endpoint)
    if provider not in _LLM_POLICIES:
        raise ValueError("Provedor desconhecido")
    label, endpoint, policy = _LLM_POLICIES[provider]
    return PrivacyNotice(
        f"privacy-v1:{provider}", endpoint, policy,
        f"O serviço {label} ({endpoint}) receberá os comentários a traduzir, os idiomas, "
        "trechos de contexto dos lances, todas as regras automáticas do glossário para o par "
        "de idiomas e sugestões do glossário que coincidam com o lote. "
        "O custo depende do modelo, da quantidade de texto e das condições da sua conta. "
        f"Consulte os termos e políticas: {policy}",
    )
