// Command awfice runs Awfice as a shared server on your network.
//
//	awfice                     start on port 8080, data next to the program
//	awfice -addr :9000         use another port
//	awfice -data D:\Awfice     keep the database and pictures somewhere else
//	awfice -addr 127.0.0.1:8080  only this computer can connect
package main

import (
	"context"
	"embed"
	"errors"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"syscall"
	"time"

	"awfice/server"
)

//go:embed index.html css js
var appFiles embed.FS

// Set at build time with -ldflags "-X main.version=1.2.3".
var version = "dev"

func main() {
	addr := flag.String("addr", ":8080", "address to listen on; 127.0.0.1:8080 limits Awfice to this computer")
	data := flag.String("data", "", "folder for the database and pictures (default: awfice-data next to the program)")
	dev := flag.String("dev", "", "serve the app from this folder instead of the built-in copy (for development)")
	allow := flag.String("allow-host", "", "extra host names people use to reach Awfice, comma-separated (e.g. office-pc.lan)")
	open := flag.Bool("open", runtime.GOOS == "windows", "open Awfice in the browser after starting")
	flag.Parse()

	dataDir := *data
	if dataDir == "" {
		exe, err := os.Executable()
		if err != nil {
			log.Fatal(err)
		}
		dataDir = filepath.Join(filepath.Dir(exe), "awfice-data")
	}
	var static fs.FS = appFiles
	if *dev != "" {
		static = os.DirFS(*dev)
	}
	var hosts []string
	if *allow != "" {
		hosts = strings.Split(*allow, ",")
	}

	srv, err := server.New(server.Config{DataDir: dataDir, Static: static, Dev: *dev != "", Version: version, AllowHosts: hosts})
	if err != nil {
		fail("Awfice couldn't open its data folder %s: %v", dataDir, err)
	}
	ln, err := net.Listen("tcp", *addr)
	if err != nil {
		srv.Close()
		if errors.Is(err, syscall.EADDRINUSE) || strings.Contains(err.Error(), "address already in use") || strings.Contains(err.Error(), "Only one usage") {
			fail("Port %s is already in use. Is Awfice already running? Use -addr :8090 to pick another port.", portOf(*addr))
		}
		fail("Awfice couldn't start on %s: %v", *addr, err)
	}
	hs := &http.Server{Handler: srv, ReadHeaderTimeout: 10 * time.Second, IdleTimeout: 2 * time.Minute}

	local, network := urls(ln.Addr().(*net.TCPAddr))
	fmt.Printf("\nAwfice %s is running.\n\n", version)
	fmt.Printf("  On this computer:   %s\n", local)
	for i, u := range network {
		label := "  On your network:    "
		if i > 0 {
			label = "                      "
		}
		fmt.Printf("%s%s\n", label, u)
	}
	fmt.Printf("  Files are kept in:  %s\n\n", dataDir)
	fmt.Println("Share a network address with people on the same network. Keep this window open; press Ctrl+C to stop.")
	if *open {
		openBrowser(local)
	}

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, os.Interrupt, syscall.SIGTERM)
	go func() {
		if err := hs.Serve(ln); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Printf("server stopped: %v", err)
			stop <- os.Interrupt
		}
	}()
	<-stop
	fmt.Println("\nStopping Awfice…")
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	hs.Shutdown(ctx)
	srv.Close()
}

func fail(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "\n"+format+"\n", args...)
	if runtime.GOOS == "windows" {
		// Keep the window open long enough to read the message when the
		// program was started by double-clicking it.
		fmt.Fprintln(os.Stderr, "\nThis window will close in 30 seconds.")
		time.Sleep(30 * time.Second)
	}
	os.Exit(1)
}

func portOf(addr string) string {
	if _, p, err := net.SplitHostPort(addr); err == nil {
		return p
	}
	return addr
}

// urls lists the address for this computer and the ones others can use.
func urls(a *net.TCPAddr) (string, []string) {
	port := a.Port
	local := fmt.Sprintf("http://localhost:%d", port)
	if a.IP != nil && !a.IP.IsUnspecified() {
		if a.IP.IsLoopback() {
			return local, nil
		}
		return local, []string{fmt.Sprintf("http://%s:%d", a.IP, port)}
	}
	var out []string
	ifaces, _ := net.Interfaces()
	for _, ifc := range ifaces {
		if ifc.Flags&net.FlagUp == 0 || ifc.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, _ := ifc.Addrs()
		for _, ad := range addrs {
			ipnet, ok := ad.(*net.IPNet)
			if !ok || ipnet.IP.To4() == nil || ipnet.IP.IsLinkLocalUnicast() {
				continue
			}
			out = append(out, fmt.Sprintf("http://%s:%d", ipnet.IP, port))
		}
	}
	sort.Strings(out)
	if hn, err := os.Hostname(); err == nil && hn != "" {
		out = append(out, fmt.Sprintf("http://%s:%d", strings.ToLower(hn), port))
	}
	return local, out
}

func openBrowser(u string) {
	var cmd *exec.Cmd
	switch runtime.GOOS {
	case "windows":
		cmd = exec.Command("rundll32", "url.dll,FileProtocolHandler", u)
	case "darwin":
		cmd = exec.Command("open", u)
	default:
		cmd = exec.Command("xdg-open", u)
	}
	_ = cmd.Start()
}
