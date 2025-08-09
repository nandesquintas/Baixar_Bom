# Baixa_Bom — Versão completa (ZIP)

Esta versão inclui:
- Login Google (Authlib)
- Sistema de limites (30 downloads/dia grátis)
- PayPal (sandbox) integração básica para comprar Premium (US$5)
- Limpeza de ficheiros temporários e handling mais robusto

## Como configurar (localmente)

1. Crie virtualenv e instale dependências:
   ```bash
   pip install -r requirements.txt
   ```
2. Crie credenciais Google OAuth (Web app) e set as redirect URIs to:
   `http://localhost:8080/auth/callback`

3. Crie conta e app no PayPal Developer (https://developer.paypal.com/)
   - Use "Sandbox" app to get `PAYPAL_CLIENT_ID` and `PAYPAL_CLIENT_SECRET`
   - For production, switch PAYPAL_SANDBOX=0 and use production credentials.

4. Exporte variáveis de ambiente (Linux/macOS):
   ```bash
   export GOOGLE_CLIENT_ID="seu-client-id"
   export GOOGLE_CLIENT_SECRET="seu-client-secret"
   export FLASK_SECRET="uma-chave-secreta-qualquer"
   export PAYPAL_CLIENT_ID="seu-paypal-client-id"
   export PAYPAL_CLIENT_SECRET="seu-paypal-client-secret"
   export PAYPAL_SANDBOX="1"
   ```

5. Execute a app:
   ```bash
   python app_full.py
   ```
6. Abra `http://localhost:8080`

## Observações
- O fluxo PayPal aqui usa redirecionamento para aprovação (approve_url). No sandbox você irá aprovar o pagamento em ambiente de teste.
- A ativação de Premium marca o usuário como `is_premium = 1` na base de dados SQLite. Não há lógica de expiração automática nesta versão (podemos adicionar).
- Recomendo usar um serviço de queue (Redis/RQ) e storage permanente se for operar em produção.
- Para deploy, serviços como Render ou Railway suportam facilmente esta app — me diga qual prefere que eu prepare um guia.

