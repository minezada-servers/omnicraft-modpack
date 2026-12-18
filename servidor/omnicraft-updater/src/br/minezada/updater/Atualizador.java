package br.minezada.updater;

import java.io.*;
import java.lang.instrument.Instrumentation;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.*;
import java.util.regex.*;

/**
 * OmniCraft Updater: antes do servidor ligar, baixa do GitHub só os arquivos do modpack que mudaram.
 *
 * Dois jeitos de usar (os dois leem omnicraft-updater.properties da pasta do servidor):
 *  - como agente:  -javaagent:omnicraft-updater.jar  em user_jvm_args.txt (roda antes do NeoForge)
 *  - como jar do servidor: java -jar omnicraft-updater.jar  sincroniza e depois inicia o NeoForge
 *    (java @user_jvm_args.txt @unix_args.txt nogui) como processo filho.
 * Se o GitHub estiver fora do ar, o servidor liga com os arquivos que já tem.
 */
public final class Atualizador {
    static final HttpClient HTTP = HttpClient.newBuilder()
            .followRedirects(HttpClient.Redirect.NORMAL).proxy(java.net.ProxySelector.getDefault()).connectTimeout(Duration.ofSeconds(20)).build();

    static void log(String s) { System.out.println("[OmniCraft Updater] " + s); System.out.flush(); }

    public static void premain(String args, Instrumentation inst) { rodar(Paths.get("").toAbsolutePath()); }

    public static void main(String[] args) throws Exception {
        Path raiz = Paths.get("").toAbsolutePath();
        instalarNeoForge(raiz);
        rodar(raiz);
        if (args.length > 0 && args[0].equals("--so-sincronizar")) return;
        List<String> cmd = new ArrayList<>();
        cmd.add(Paths.get(System.getProperty("java.home"), "bin", "java").toString());
        boolean temXmx = false;
        if (Files.exists(raiz.resolve("user_jvm_args.txt"))) {
            cmd.add("@user_jvm_args.txt");
            for (String l : Files.readAllLines(raiz.resolve("user_jvm_args.txt")))
                if (l.strip().startsWith("-Xmx")) temXmx = true;
        }
        if (!temXmx) {
            // o painel deu -Xmx para este processo; o servidor fica com quase tudo
            long mb = Runtime.getRuntime().maxMemory() / 1024 / 1024;
            long filho = Math.max(1024, mb - Math.max(256, mb / 10));
            cmd.add("-Xmx" + filho + "M");
            cmd.add("-Xms" + Math.min(filho, 4096) + "M");
        }
        String argsFile = Files.exists(raiz.resolve("unix_args.txt")) ? "unix_args.txt"
                : "libraries/net/neoforged/neoforge/" + versaoNeo(raiz) + "/unix_args.txt";
        cmd.add("@" + argsFile);
        cmd.add("nogui");
        cmd.addAll(Arrays.asList(args));
        log("Iniciando o servidor: " + String.join(" ", cmd));
        Process p = new ProcessBuilder(cmd).directory(raiz.toFile()).inheritIO().start();
        Runtime.getRuntime().addShutdownHook(new Thread(() -> { if (p.isAlive()) { p.destroy(); try { p.waitFor(); } catch (InterruptedException ignored) {} } }));
        System.exit(p.waitFor());
    }

    /** Na primeira vez (sem a pasta libraries do NeoForge), baixa e roda o instalador oficial. */
    static void instalarNeoForge(Path raiz) throws Exception {
        Properties cfg = new Properties();
        Path arq = raiz.resolve("omnicraft-updater.properties");
        if (Files.exists(arq)) try (Reader r = Files.newBufferedReader(arq, StandardCharsets.UTF_8)) { cfg.load(r); }
        String v = cfg.getProperty("neoforge", "21.1.268").strip();
        if (Files.exists(raiz.resolve("libraries/net/neoforged/neoforge/" + v + "/unix_args.txt"))) return;
        log("NeoForge " + v + " não está instalado. Baixando o instalador oficial (só na primeira vez)...");
        String url = "https://maven.neoforged.net/releases/net/neoforged/neoforge/" + v + "/neoforge-" + v + "-installer.jar";
        Path inst = raiz.resolve("neoforge-" + v + "-installer.jar");
        Files.write(inst, pedir(url, "*/*"));
        Process p = new ProcessBuilder(Paths.get(System.getProperty("java.home"), "bin", "java").toString(),
                "-jar", inst.getFileName().toString(), "--installServer", ".").directory(raiz.toFile()).inheritIO().start();
        int fim = p.waitFor();
        Files.deleteIfExists(inst);
        Files.deleteIfExists(raiz.resolve(inst.getFileName() + ".log"));
        if (fim != 0 || !Files.exists(raiz.resolve("libraries/net/neoforged/neoforge/" + v + "/unix_args.txt")))
            throw new IOException("a instalação do NeoForge falhou (código " + fim + ")");
        log("NeoForge " + v + " instalado.");
    }

    static String versaoNeo(Path raiz) throws IOException {
        try (var s = Files.list(raiz.resolve("libraries/net/neoforged/neoforge"))) {
            return s.map(x -> x.getFileName().toString()).sorted().reduce((a, b) -> b).orElseThrow();
        }
    }

    // ------------------------------------------------------------------

    static void rodar(Path raiz) {
        long t0 = System.currentTimeMillis();
        try {
            Properties cfg = new Properties();
            Path arq = raiz.resolve("omnicraft-updater.properties");
            if (Files.exists(arq)) try (Reader r = Files.newBufferedReader(arq, StandardCharsets.UTF_8)) { cfg.load(r); }
            if (!Boolean.parseBoolean(cfg.getProperty("ativo", "true"))) { log("Desativado (ativo=false)."); return; }
            String repo = cfg.getProperty("repositorio", "minezada-servers/omnicraft-modpack");
            String ramo = cfg.getProperty("branch", "main");
            List<String> pastas = Arrays.asList(cfg.getProperty("pastas", "mods,config,kubejs,defaultconfigs").split("\\s*,\\s*"));
            sincronizar(raiz, repo, ramo, pastas);
            log("Pronto em " + (System.currentTimeMillis() - t0) / 1000 + "s.");
        } catch (Exception e) {
            log("Não deu para atualizar agora (" + e + "). O servidor vai ligar com os arquivos que já tem.");
        }
    }

    record Item(String caminho, String sha, long tamanho) {}

    static void sincronizar(Path raiz, String repo, String ramo, List<String> pastas) throws Exception {
        String commit = campo(get("https://api.github.com/repos/" + repo + "/commits/" + ramo, "application/vnd.github.sha"), null);
        commit = commit.trim();
        if (!commit.matches("[0-9a-f]{40}")) throw new IOException("resposta estranha do GitHub: " + commit);
        Path marca = raiz.resolve("omnicraft-updater.ultimo");
        log("Modpack no GitHub: " + repo + "@" + commit.substring(0, 7));

        String arvore = get("https://api.github.com/repos/" + repo + "/git/trees/" + commit + "?recursive=1", "application/vnd.github+json");
        if (arvore.contains("\"truncated\":true")) throw new IOException("árvore do repositório grande demais");
        List<Item> itens = new ArrayList<>();
        Matcher m = Pattern.compile("\\{\"path\":\"((?:[^\"\\\\]|\\\\.)*)\",\"mode\":\"\\d+\",\"type\":\"blob\",\"sha\":\"([0-9a-f]{40})\",\"size\":(\\d+)").matcher(arvore);
        while (m.find()) itens.add(new Item(desescapar(m.group(1)), m.group(2), Long.parseLong(m.group(3))));
        if (itens.isEmpty()) throw new IOException("árvore vazia");

        // mods só de cliente (lista mantida no repositório)
        List<Pattern> cliente = new ArrayList<>();
        for (Item it : itens) if (it.caminho.equals("servidor/somente-cliente.txt")) {
            for (String l : baixarTexto(repo, commit, it.caminho).split("\\R")) {
                l = l.strip();
                if (l.isEmpty() || l.startsWith("#")) continue;
                cliente.add(Pattern.compile(("\\Q" + l.toLowerCase(Locale.ROOT) + "\\E").replace("*", "\\E.*\\Q").replace("?", "\\E.\\Q")));
            }
        }
        List<String> ignorar = List.of(".bak", ".log", ".pw.toml", ".ds_store", "thumbs.db");

        Map<String, Item> desejados = new TreeMap<>();
        for (Item it : itens) {
            String top = it.caminho.contains("/") ? it.caminho.substring(0, it.caminho.indexOf('/')) : "";
            if (!pastas.contains(top)) continue;
            String nome = it.caminho.substring(it.caminho.lastIndexOf('/') + 1).toLowerCase(Locale.ROOT);
            if (ignorar.stream().anyMatch(nome::endsWith)) continue;
            if (top.equals("mods")) {
                if (it.caminho.indexOf('/', 5) >= 0 || !nome.endsWith(".jar")) continue;
                if (cliente.stream().anyMatch(p -> p.matcher(nome).matches())) continue;
            }
            desejados.put(it.caminho, it);
        }

        int baixados = 0, apagados = 0; long bytes = 0;
        for (Item it : desejados.values()) {
            Path destino = raiz.resolve(it.caminho);
            if (Files.exists(destino) && Files.size(destino) == it.tamanho && shaGit(destino).equals(it.sha)) continue;
            log("Baixando " + it.caminho + " (" + it.tamanho / 1024 + " KB)");
            byte[] dados = baixar(repo, commit, it.caminho);
            if (!shaGit(dados).equals(it.sha)) throw new IOException("arquivo veio corrompido: " + it.caminho);
            Files.createDirectories(destino.getParent());
            Path tmp = destino.resolveSibling(destino.getFileName() + ".baixando");
            Files.write(tmp, dados);
            Files.move(tmp, destino, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            baixados++; bytes += dados.length;
        }
        if (pastas.contains("mods") && Files.isDirectory(raiz.resolve("mods"))) {
            try (var s = Files.list(raiz.resolve("mods"))) {
                for (Path p : (Iterable<Path>) s::iterator) {
                    String n = p.getFileName().toString();
                    if (Files.isRegularFile(p) && n.endsWith(".jar") && !desejados.containsKey("mods/" + n)) {
                        log("Removendo mod que saiu do pack: " + n);
                        Files.delete(p); apagados++;
                    }
                }
            }
        }
        Files.writeString(marca, commit + "\n");
        log(baixados == 0 && apagados == 0 ? "Tudo igual ao modpack, nada para baixar."
                : "Atualizado: " + baixados + " arquivo(s) baixado(s) (" + bytes / 1024 / 1024 + " MB), " + apagados + " mod(s) removido(s).");
    }

    // ------------------------------------------------------------------

    static String campo(String s, String ignorado) { return s; }

    static String desescapar(String s) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c != '\\') { b.append(c); continue; }
            char n = s.charAt(++i);
            switch (n) {
                case 'u' -> { b.append((char) Integer.parseInt(s.substring(i + 1, i + 5), 16)); i += 4; }
                case 'n' -> b.append('\n');
                case 't' -> b.append('\t');
                default -> b.append(n);
            }
        }
        return b.toString();
    }

    static String get(String url, String accept) throws Exception {
        return new String(pedir(url, accept), StandardCharsets.UTF_8);
    }

    static byte[] pedir(String url, String accept) throws Exception {
        Exception ultimo = null;
        for (int t = 0; t < 4; t++) {
            try {
                HttpRequest r = HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofMinutes(5))
                        .header("Accept", accept).header("User-Agent", "omnicraft-updater").build();
                HttpResponse<byte[]> resp = HTTP.send(r, HttpResponse.BodyHandlers.ofByteArray());
                if (resp.statusCode() == 200) return resp.body();
                ultimo = new IOException("HTTP " + resp.statusCode() + " em " + url);
                if (resp.statusCode() == 404) break;
            } catch (IOException e) { ultimo = e; }
            Thread.sleep(2000L * (t + 1));
        }
        throw ultimo;
    }

    static String urlArquivo(String repo, String commit, String caminho) {
        StringBuilder b = new StringBuilder("https://raw.githubusercontent.com/" + repo + "/" + commit);
        for (String parte : caminho.split("/")) b.append('/').append(URLEncoder.encode(parte, StandardCharsets.UTF_8).replace("+", "%20"));
        return b.toString();
    }

    static byte[] baixar(String repo, String commit, String caminho) throws Exception { return pedir(urlArquivo(repo, commit, caminho), "*/*"); }

    static String baixarTexto(String repo, String commit, String caminho) throws Exception { return new String(baixar(repo, commit, caminho), StandardCharsets.UTF_8); }

    static String shaGit(Path p) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-1");
        md.update(("blob " + Files.size(p) + "\0").getBytes(StandardCharsets.US_ASCII));
        try (InputStream in = Files.newInputStream(p)) {
            byte[] buf = new byte[1 << 16]; int n;
            while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
        }
        return HexFormat.of().formatHex(md.digest());
    }

    static String shaGit(byte[] dados) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-1");
        md.update(("blob " + dados.length + "\0").getBytes(StandardCharsets.US_ASCII));
        md.update(dados);
        return HexFormat.of().formatHex(md.digest());
    }
}
