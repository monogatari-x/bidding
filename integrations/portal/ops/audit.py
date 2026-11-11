"""Run via docker exec -i workbench-openwebui python -; read-only, no secrets."""
import sqlite3,json
c=sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True)
for row in c.execute("select name, (select count(*) from access_grant a where a.resource_type='knowledge' and a.resource_id=k.id and a.principal_type='user' and a.principal_id='*' and a.permission='read') from knowledge k"):
 print('knowledge public-to-authenticated',row)
print('DeepSeek shared',c.execute("select count(*) from access_grant where resource_type='model' and resource_id='deepseek-chat' and principal_type='user' and principal_id='*' and permission='read'").fetchone()[0])
print('default model',c.execute("select value from config where key='ui.default_models'").fetchone()[0])
