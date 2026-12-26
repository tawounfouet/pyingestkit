# Guide pratique : acquisition HTTP, protection anti-SSRF et OAuth 2.0

Ce guide montre comment lire une ressource HTTP(S) avec `HttpSourceConnector`, limiter les destinations avec `HttpAccessPolicy`, envoyer une requête `POST` ou `PUT`, et s'authentifier avec OAuth 2.0.

Installez l'extra HTTP : `pip install "pyingestkit[http]"`.

Les blocs Python de cette page sont exécutés par la suite de tests, avec un faux serveur à la place du réseau.

---

## 1. Lire une ressource

```python
from pyingestkit.adapters.http import HttpAccessPolicy, HttpSourceConnector
from pyingestkit.domain.acquisition import AcquisitionRequest, AcquisitionStatus
from pyingestkit.domain.runtime import CorrelationContext
from pyingestkit.domain.shared import IngestionRunId
from pyingestkit.domain.sources import Source

policy = HttpAccessPolicy(allowed_hosts=("api.partner.example",))
connector = HttpSourceConnector(policy=policy)

run_id = IngestionRunId.new()
request = AcquisitionRequest(
    source=Source.http(url="https://api.partner.example/v1/customers.csv?page=2"),
    ingestion_run_id=run_id,
    correlation=CorrelationContext(ingestion_run_id=str(run_id)),
)
result = connector.acquire(request)

if result.status is AcquisitionStatus.SUCCEEDED:
    print(f"{result.size_bytes} octets reçus, SHA-256 {result.checksum}")
else:
    print(result.failure.error_code, result.failure.message_summary)
```

`acquire` ne lève pas d'exception pour une erreur réseau ou un statut HTTP d'erreur : lisez `result.failure`.

Dans un pipeline complet, enregistrez le connecteur dans un `SourceRegistry` et laissez `IngestionRuntime` appeler `acquire` :

```python
from pyingestkit.application.sources import SourceRegistry

sources = SourceRegistry()
sources.register(connector)
```

---

## 2. Limiter les destinations

`allowed_hosts` est obligatoire : aucun autre hôte n'est contacté, même après une redirection. Par défaut, seul HTTPS est accepté, sur le port 443.

```python
policy = HttpAccessPolicy(
    allowed_hosts=("api.partner.example", "erp.interne.example"),
    allowed_ports=(8443,),
    allowed_ip_ranges=("10.150.0.0/16",),
    timeout_seconds=20.0,
    max_bytes=50 * 1024 * 1024,
)
```

| Paramètre | Défaut | Effet |
| :--- | :--- | :--- |
| `allow_http` | `False` | Autorise `http://` |
| `allowed_ports` | `()` | Ports acceptés en plus de 443 et 80 |
| `allowed_ip_ranges` | `()` | Plages privées autorisées |
| `allow_private_networks` | `False` | Autorise toutes les plages privées |
| `max_redirects` | `5` | Nombre maximal de redirections |

Avant chaque connexion, toutes les adresses IP de l'hôte sont vérifiées, et la connexion s'ouvre directement sur une adresse vérifiée. Un changement de DNS entre la vérification et la connexion est donc sans effet. Le certificat TLS reste vérifié avec le nom d'hôte d'origine.

Les adresses de bouclage (`127.0.0.1`), de métadonnées cloud (`169.254.169.254`), de multidiffusion et réservées sont toujours refusées, même avec `allow_private_networks=True`. Préférez `allowed_ip_ranges`, qui n'ouvre que la plage utile.

Un échec de résolution DNS donne `acquisition.http.ssrf_blocked`.

**Autorité de certification interne.** Les variables `SSL_CERT_FILE` et `SSL_CERT_DIR` sont prises en compte.

**Proxy sortant.** Le client par défaut se connecte directement et ignore `HTTPS_PROXY`. Pour passer par un proxy, fournissez votre propre client à `HttpSourceConnector(client=...)`. La vérification de l'adresse au moment de la connexion dépend alors de ce client.

---

## 3. Envoyer un `POST` ou un `PUT`

La méthode et le corps se déclarent dans les métadonnées de la source, un tuple de paires de chaînes :

```python
import json

search = Source.http(
    url="https://api.partner.example/v1/customers/search",
    metadata=(
        ("http_method", "POST"),
        ("http_payload", json.dumps({"status": "active", "limit": 1000})),
        ("http_idempotent", "true"),
    ),
)
```

| Clé | Valeur |
| :--- | :--- |
| `http_method` | `GET` (défaut), `HEAD`, `POST` ou `PUT` |
| `http_payload` | Corps de la requête |
| `http_idempotent` | `true` si la requête peut être envoyée plusieurs fois sans risque, `false` par défaut |

**Un `POST` ou un `PUT` n'est envoyé qu'une fois.** Après un délai expiré ou une erreur 5xx, le serveur a peut-être déjà traité la requête, et la renvoyer pourrait créer un doublon. Déclarez `http_idempotent` à `true` seulement si la répétition est sans effet, par exemple pour une recherche.

Aucun en-tête `Content-Type` n'est ajouté. Si l'API en exige un, renvoyez-le depuis le résolveur d'identifiants de la section suivante.

---

## 4. S'authentifier

La source ne porte qu'une référence. Le secret est lu au moment de la requête et n'est jamais enregistré.

```python
import os

from pyingestkit.adapters.http import HttpCredentialResolverV2
from pyingestkit.domain.resources import CredentialReference


def headers_for(reference: CredentialReference) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {os.environ['PARTNER_API_TOKEN']}",
        "Content-Type": "application/json",
    }


connector = HttpSourceConnector(
    policy=policy,
    credential_resolver=HttpCredentialResolverV2(headers_for),
)
source = Source.http(
    url="https://api.partner.example/v1/orders.csv",
    credential=CredentialReference("partner-api", provider="env"),
)
```

### OAuth 2.0

`OAuthTokenManager` demande le jeton, le garde en mémoire et le renouvelle avant son expiration. La source doit déclarer un `credential`, sinon aucun jeton n'est envoyé.

```python
from pyingestkit.adapters.http import ClientCredentialsOAuthProvider, OAuthTokenManager

manager = OAuthTokenManager(
    provider=ClientCredentialsOAuthProvider(
        token_url="https://auth.partner.example/oauth/token",
        client_id="ingest-service",
        client_secret=os.environ["PARTNER_CLIENT_SECRET"],
        scopes=("datasets:read",),
    ),
    clock_skew_seconds=60.0,
)
connector = HttpSourceConnector(policy=policy, oauth_manager=manager)
```

Avec un jeton de rafraîchissement :

```python
from pyingestkit.adapters.http import RefreshTokenOAuthProvider

manager = OAuthTokenManager(
    provider=RefreshTokenOAuthProvider(
        token_url="https://auth.partner.example/oauth/token",
        client_id="ingest-service",
        refresh_token=os.environ["PARTNER_REFRESH_TOKEN"],
        client_secret=os.environ["PARTNER_CLIENT_SECRET"],
    )
)
```

Sur une réponse 401, le jeton est renouvelé et la requête renvoyée une seule fois, y compris pour un `POST` : le serveur l'avait refusée.

---

## 5. Redirections

Chaque redirection est vérifiée avec la même politique avant d'être suivie.

- **Changement d'origine** (schéma, hôte ou port) : les en-têtes d'authentification ne sont pas transmis, et ne sont pas rétablis ensuite.
- **303, ou 301 et 302 après un `POST`** : la suite est un `GET` sans corps.
- **307 et 308 avec un corps, vers une autre origine** : l'acquisition échoue avec `acquisition.http.redirect_forbidden`.

---

## 6. Réessais et échecs incertains

`GET` et `HEAD`, ainsi que les écritures déclarées idempotentes, sont envoyés au plus `max_attempts` fois (3 par défaut) après un délai expiré, une erreur de transport ou un statut 408, 425, 429, 500, 502, 503 ou 504. L'attente est aléatoire, entre zéro et un plafond qui double à chaque essai. Un en-tête `Retry-After` en secondes est respecté, jusqu'à `max_retry_after_seconds`.

Pour un `POST` ou un `PUT` interrompu, l'échec indique que le résultat est inconnu :

| Situation | `uncertainty` | `retryability` |
| :--- | :--- | :--- |
| `GET` | `KNOWN` | `RETRYABLE` |
| `POST` ou `PUT` | `REQUIRES_RECONCILIATION` | `RETRYABLE_AFTER_RECONCILIATION` |
| `POST` ou `PUT` déclaré idempotent | `REQUIRES_RECONCILIATION` | `RETRYABLE` |

Dans le deuxième cas, vérifiez l'état côté serveur avant de relancer l'ingestion.

---

## 7. Paramètres d'URL enregistrés

L'URL enregistrée dans la provenance ne garde que les paramètres connus : `page`, `page_size`, `per_page`, `limit`, `offset`, `sort`, `order` et `format`. Les autres sont envoyés au serveur mais retirés des preuves, car un paramètre inconnu peut contenir un secret. Leur nombre figure dans `redacted_query_fields`.

Pour garder un paramètre utile à la traçabilité, déclarez la liste complète :

```python
policy = HttpAccessPolicy(
    allowed_hosts=("api.partner.example",),
    persisted_query_parameters=("page", "region", "dataset"),
)
```

Deux URL qui ne diffèrent que par un paramètre retiré ont le même `resource_id`. Déclarez les paramètres qui distinguent vos ressources.

Un nom qui évoque un secret, comme `token` ou `client_secret`, est refusé dans cette liste.

Le client par défaut n'écrit pas les URL dans les journaux. Si vous fournissez votre propre `httpx.Client`, HTTPX journalise chaque URL complète au niveau `INFO`.

---

## 8. Pagination HTTP Bornée, Proxy d'Entreprise & OAuth Fail-Safe

### Pagination composable (`PaginatedHttpSourceConnector`)

Pour collecter des APIs paginées (RFC 8288 `Link: rel="next"`, curseur JSON `JsonCursorPagination`, ou `OffsetLimitPagination`) tout en héritant de toute la protection anti-SSRF, OAuth et retry de `HttpSourceConnector` :

```python
from pyingestkit.adapters.http import (
    HttpAccessPolicy,
    HttpPaginationPolicy,
    HttpSourceConnector,
    LinkHeaderPagination,
    PaginatedHttpSourceConnector,
)

paginated_connector = PaginatedHttpSourceConnector(
    connector=HttpSourceConnector(
        policy=HttpAccessPolicy(
            allowed_hosts=("api.partner.example",),
            proxy_url="https://proxy.corp.example:3128",
        ),
    ),
    strategy=LinkHeaderPagination(),
    pagination_policy=HttpPaginationPolicy(
        max_pages=50,
        max_total_bytes=64 * 1024 * 1024,
        fail_on_truncation=True,
    ),
)

result = paginated_connector.acquire(request)
```

- **Détection de cycle** : si une URL de page est renvoyée deux fois, l'acquisition s'arrête avec `acquisition.http.pagination_cycle`.
- **Zéro troncature silencieuse** : si `max_pages` est atteint alors qu'une page suivante existe (`fail_on_truncation=True`), l'acquisition échoue avec `acquisition.http.pagination_limit_exceeded`.
- **OAuth initial fail-safe** : toute erreur lors de l'obtention initiale du jeton OAuth (`OAuthError`, timeout, SSRF, réponse trop volumineuse) est traduite en `AcquisitionResult(status=FAILED)` avec `OutcomeUncertainty.KNOWN` et fermeture garantie du transport HTTP.
