# HA Butler

Un assistente AI che vive dentro Home Assistant. Gli parli dalla barra laterale e lui legge i sensori, crea automazioni e dashboard e ti guida nell'aggiunta dei dispositivi. **Ogni modifica ti viene mostrata prima e si applica solo quando premi "Approva".**

## Come funziona

- **Pannello "Butler"** nella barra laterale (solo amministratori): chat, anteprima di ogni modifica, pulsanti Approva / Rifiuta.
- **Provider AI a scelta**: Claude (Anthropic) o OpenAI, con la tua API key.
- **Strumenti di [HA-MCP](https://github.com/homeassistant-ai/ha-mcp)**: circa 87 strumenti per automazioni, script, scene, helper, dashboard, integrazioni, dispositivi, storico e log. HA Butler li usa tramite l'API LLM di Home Assistant, senza configurazioni extra.
- **Senza HA-MCP** funziona lo stesso, ma solo con l'API Assist integrata: legge gli stati e comanda i dispositivi, non modifica la configurazione.

### Cosa richiede approvazione

| Tipo di strumento | Esempi | Approvazione |
| --- | --- | --- |
| Lettura | stati, storico, configurazione esistente, ricerca | Mai |
| Comandi ai dispositivi | accendi, spegni, luminosità | Solo se attivi l'opzione |
| Tutto il resto | automazioni, dashboard, integrazioni, servizi, riavvio | Sempre |

## Installazione

1. Requisiti: Home Assistant 2026.12 o successivo.
2. Installa **HA-MCP** dal Marketplace di Home Assistant (consigliato).
3. In HACS aggiungi questo repository come *Custom repository* (categoria Integration) e installa **HA Butler**.
4. Riavvia Home Assistant, poi *Impostazioni > Dispositivi e servizi > Aggiungi integrazione > HA Butler*.
5. Scegli il provider, incolla la API key e scegli il modello. Il modello predefinito per Claude è `claude-opus-5-5`.

Con Claude, HA Butler attiva il fallback automatico del server: se il modello rifiuta una richiesta per le sue regole di sicurezza, l'API riprova con un modello di riserva.

## Sviluppo

```bash
pip install -r requirements_test.txt
pytest -q
```

## Stato

Versione 0.1 (fase 0): chat, strumenti HA-MCP, approvazioni. In arrivo: anteprima con differenze rispetto alla versione attuale, annulla, conversazioni salvate, "Sign in with ChatGPT".

Licenza MIT.
