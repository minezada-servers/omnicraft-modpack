# OmniCraft Updater (servidor)

Toda vez que o servidor liga, este jar compara a pasta do servidor com a branch `main`
deste repositório e baixa só o que mudou (mods, config, kubejs, defaultconfigs).
Mods que saíram do pack são apagados, e os de `servidor/somente-cliente.txt` nunca vão para o servidor.
O mundo, `server.properties`, ops e whitelist nunca são tocados. Se o GitHub estiver fora do ar,
o servidor liga normalmente com os arquivos que já tem.

## Instalar na LuraHost

1. Envie `omnicraft-updater.jar` e `omnicraft-updater.properties` para a raiz do servidor.
2. Escolha um dos dois:
   - **user_jvm_args.txt**: acrescente a linha `-javaagent:omnicraft-updater.jar` (funciona se o comando
     de inicialização do painel usar `@user_jvm_args.txt`);
   - **jar do servidor** (recomendado na LuraHost): em Inicialização, coloque `omnicraft-updater.jar` como arquivo
     jar. Se faltar o NeoForge, ele baixa e roda o instalador oficial (versão em `neoforge=`), sincroniza e inicia o
     NeoForge como processo filho com `@user_jvm_args.txt @unix_args.txt nogui`. Sem `-Xmx` no user_jvm_args.txt,
     o servidor fica com a memória do painel menos 10%.
3. Para atualizar: reinicie o servidor. Dá para agendar um reinício diário em **Tarefas**.

Atenção: arquivos de `config/` editados direto no servidor voltam ao que está no GitHub no próximo
reinício (inclusive quests editadas pelo modo de edição do FTB Quests). Edite pelo modpack.

## Compilar

```
javac --release 21 -d out src/br/minezada/updater/Atualizador.java
jar cfm omnicraft-updater.jar MANIFEST.MF -C out .
```
