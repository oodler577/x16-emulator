// SPDX-License-Identifier: BSD-2-Clause
#include "meatloaf_device.h"
#ifndef __EMSCRIPTEN__
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <stdexcept>
#include <array>
#include <atomic>
#include <condition_variable>
#include <deque>
#include <filesystem>
#include <fstream>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include <curl/curl.h>
#ifdef _WIN32
#include <SDL.h>
#endif

namespace {
namespace fs = std::filesystem;
constexpr size_t limit = 512 * 1024;
constexpr size_t line_limit = 4096;
enum Kind { HTTP, FILE_READ, FILE_WRITE, DIRECTORY };
enum Mode { NONE, READ, WRITE, FULL, COMMAND };
enum View { BODY, STATUS, HEADERS };

struct Job {
    Kind kind = HTTP;
    std::string name, method = "GET", input, body, headers, error;
    std::vector<std::string> request_headers;
    bool replace = false;
    long http_status = 0;
    std::atomic<bool> done{false}, cancel{false};
};
using Task = std::shared_ptr<Job>;
struct Channel {
    Mode mode = NONE;
    Kind kind = HTTP;
    View view = BODY;
    std::string name, method = "GET", buffer, line, output;
    std::vector<std::string> headers;
    bool replace = false, overflow = false, prepared = false;
    size_t pos = 0;
    Task job;
};
std::array<Channel,16> channels;
std::deque<Task> queue;
std::vector<Task> writes;
std::mutex mutex;
std::condition_variable cv;
std::thread worker;
Task active;
fs::path root;
std::string base_url, folder, status, ml_resolver;
#ifdef _WIN32
std::string portable_ca_bundle;
#endif
bool readonly = false, stopping = false, started = false, write_failed = false;

std::string lower(std::string s) {
    for (char &c : s) if (c >= 'A' && c <= 'Z') c += 'a'-'A';
    return s;
}
// Firmware U8Char conversion for ASCII/PETSCII text commands.
// Raw stream contents are never passed through this routine.
std::string from_pet(const std::string &s) {
    std::string out;
    for (unsigned char c:s) {
        unsigned code = c;
        if (c >= 0x41 && c <= 0x5a) code = c + 32;
        else if (c >= 0xc1 && c <= 0xda) code = c - 128;
        else if (c >= 0x61 && c <= 0x7a) code = 0xe021 + c - 0x61;
        if (!code) continue;
        if (code < 128) out += char(code);
        else if (code < 2048) {
            out += char(0xc0 | (code >> 6)); out += char(0x80 | (code & 63));
        } else {
            out += char(0xe0 | (code >> 12));
            out += char(0x80 | ((code >> 6) & 63)); out += char(0x80 | (code & 63));
        }
    }
    return out;
}
bool http_url(const std::string &s) {
    auto l=lower(s);
    return l.rfind("http://",0)==0 || l.rfind("https://",0)==0;
}
bool ml_url(const std::string &s) {
    return lower(s).rfind("ml:",0)==0;
}
bool remote_url(const std::string &s) { return http_url(s)||ml_url(s); }
std::string join_remote(std::string base,const std::string &child) {
    // A mounted URL/short code behaves as a directory. Preserve a query only
    // when reading the mount itself, not when opening a child.
    auto query=base.find_first_of("?#");
    if(query!=std::string::npos) base.resize(query);
    if(base.empty()||base.back()!='/') base+='/';
    return base+child;
}
bool valid_ml(const std::string &s) {
    if(!ml_url(s)) return false;
    auto code=s.substr(3,s.find_first_of("/?#",3)-3);
    return !code.empty() && code.find_first_not_of(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~$*") == std::string::npos;
}
void set_status(const char *s) { status=s; channels[15].prepared=false; channels[15].pos=0; }
void ok() { set_status("00,OK,00,00\r"); }
void syntax() { set_status("30,SYNTAX ERROR,00,00\r"); }
void not_ready() { set_status("74,DRIVE NOT READY,00,00\r"); }
void protected_disk() { set_status("26,WRITE PROTECT ON,00,00\r"); }

// Reject absolute paths, parent traversal and symlinks (including within root).
// Lookup is case-insensitive only if no exact spelling exists.
fs::path local_path(const std::string &name, bool create=false) {
    if (root.empty()) throw std::runtime_error("No local root configured");
    fs::path rel=fs::u8path(name);
    if (rel.is_absolute() || rel.has_root_path() || name.find('\\')!=std::string::npos)
        throw std::runtime_error("Absolute path rejected");
    fs::path out=root;
    for (const auto &part:rel) {
        if (part=="." || part.empty()) continue;
        if (part==".." || part.u8string().find(':')!=std::string::npos)
            throw std::runtime_error("Parent traversal rejected");
        fs::path candidate=out/part;
        auto st=fs::symlink_status(candidate);
        if (!fs::exists(st) && !fs::is_symlink(st)) {
            fs::path match;
            if (fs::is_directory(out)) for (auto &e:fs::directory_iterator(out)) {
                if (lower(e.path().filename().u8string())==lower(part.u8string())) {
                    if (!match.empty()) throw std::runtime_error("Ambiguous filename");
                    match=e.path();
                }
            }
            if (!match.empty()) candidate=match;
            else if (!create) throw std::runtime_error("File not found");
        }
        if (fs::is_symlink(fs::symlink_status(candidate))) throw std::runtime_error("Symlink rejected");
        out=candidate;
    }
    return out;
}
void append_byte(std::string &s, unsigned n) { s+=char(n & 255); }
void directory_line(std::string &s, unsigned blocks, const std::string &line) {
    if (s.size()+line.size()+7>limit) throw std::runtime_error("Directory too large");
    // Standard directory stream: dummy nonzero link, block count, text, NUL.
    s += "\1\1"; append_byte(s,blocks); append_byte(s,blocks>>8); s+=line; s+='\0';
}
void local_io(Job &j) {
    fs::path p=local_path(j.name,j.kind==FILE_WRITE);
    if (j.kind==DIRECTORY) {
        j.body="\1\4";
        directory_line(j.body,0,"\x12\"MEATLOAF        \" 00 2A");
        for (auto &e:fs::directory_iterator(p)) {
            if (e.is_symlink()) continue;
            std::string n=e.path().filename().u8string();
            for (char &c:n) if (c>='a' && c<='z') c-=32;
            n.resize(16,' ');
            unsigned blocks=e.is_regular_file()?unsigned(std::min<uintmax_t>(65535,(e.file_size()+253)/254)):0;
            directory_line(j.body,blocks,"\""+n+"\" "+(e.is_directory()?"DIR":"PRG"));
        }
        directory_line(j.body,0,"BLOCKS FREE."); j.body.append(2,'\0');
    } else if (j.kind==FILE_READ) {
        if (!fs::is_regular_file(p) || fs::file_size(p)>limit) throw std::runtime_error("File unavailable or too large");
        std::ifstream f(p,std::ios::binary);
        char buf[8192];
        while (f.read(buf,sizeof buf) || f.gcount()) {
            if (j.body.size()+size_t(f.gcount())>limit || j.cancel) throw std::runtime_error("Read canceled/too large");
            j.body.append(buf,size_t(f.gcount()));
        }
        if (!f.eof() || f.bad()) throw std::runtime_error("Read failed");
    } else {
        if (readonly || j.cancel) throw std::runtime_error("Write prohibited");
        // Exclusive creation using C11 mode x. Replacement requires explicit @.
        #ifdef _WIN32
        std::FILE *f=_wfopen(p.c_str(),j.replace?L"wb":L"wbx");
#else
        std::FILE *f=std::fopen(p.c_str(),j.replace?"wb":"wbx");
#endif
        if (!f) throw std::runtime_error("File exists or cannot open");
        size_t n=std::fwrite(j.input.data(),1,j.input.size(),f);
        int rc=std::fclose(f);
        if (n!=j.input.size() || rc) throw std::runtime_error("Write failed");
    }
}
size_t receive(char *p,size_t size,size_t nmemb,void *arg) {
    std::string &s=*static_cast<std::string*>(arg);
    size_t n=size*nmemb;
    if (s.size()+n>limit) return 0;
    s.append(p,n); return n;
}
int progress(void *arg,curl_off_t,curl_off_t,curl_off_t,curl_off_t) {
    return static_cast<Job*>(arg)->cancel?1:0;
}
// The portable Windows ZIP ships a CA bundle next to the executable.
// Unlike CLI curl, libcurl cannot be assumed to discover it from the
// current directory or a build-machine path. Read via UTF-8 filesystem
// path and pass the certificate bytes directly; do not disable validation.
void load_portable_ca() {
#ifdef _WIN32
    portable_ca_bundle.clear();
    char *base=SDL_GetBasePath();
    if (!base) return;
    auto path=fs::u8path(base)/"curl-ca-bundle.crt";
    SDL_free(base);
    std::error_code ec;
    auto n=fs::file_size(path,ec);
    if (ec || !n || n>4*1024*1024) return;
    std::ifstream in(path,std::ios::binary);
    if (!in) return;
    portable_ca_bundle.resize(static_cast<size_t>(n));
    if (!in.read(portable_ca_bundle.data(),static_cast<std::streamsize>(n)))
        portable_ca_bundle.clear();
    else fprintf(stderr,"Meatloaf: loaded portable TLS CA bundle\n");
#endif
}
bool set_portable_ca(CURL *h) {
#ifdef _WIN32
    if (!portable_ca_bundle.empty()) {
        curl_blob certs{portable_ca_bundle.data(),portable_ca_bundle.size(),CURL_BLOB_COPY};
        return curl_easy_setopt(h,CURLOPT_CAINFO_BLOB,&certs)==CURLE_OK;
    }
#endif
    return true;
}
// The public Meatloaf endpoint maps a code to a redirect target. Resolve
// independently of the user's method and headers (especially POST/PUT).
// No writes or caller-supplied credentials are sent to the short-code service.
std::string resolve_ml(Job &j) {
    if(!valid_ml(j.name)) throw std::runtime_error("Invalid ML short code");
    auto end=j.name.find_first_of("/?#",3);
    std::string request=ml_resolver+lower(j.name.substr(3,end-3));
    std::string suffix=end==std::string::npos?"":j.name.substr(end);
    if(!suffix.empty()&&suffix.front()=='?') {
        request+="&"+suffix.substr(1);
        suffix.clear();
    }
    CURL *h=curl_easy_init();
    if(!h) throw std::runtime_error("Cannot create resolver");
    if(!set_portable_ca(h)) { curl_easy_cleanup(h); throw std::runtime_error("Cannot configure TLS CA bundle"); }
    std::string discard, target;
    curl_easy_setopt(h,CURLOPT_URL,request.c_str());
    curl_easy_setopt(h,CURLOPT_PROTOCOLS_STR,"http,https");
    curl_easy_setopt(h,CURLOPT_REDIR_PROTOCOLS_STR,"http,https");
    curl_easy_setopt(h,CURLOPT_FOLLOWLOCATION,0L);
    curl_easy_setopt(h,CURLOPT_CONNECTTIMEOUT_MS,4000L);
    curl_easy_setopt(h,CURLOPT_TIMEOUT_MS,10000L);
    curl_easy_setopt(h,CURLOPT_NOSIGNAL,1L);
    curl_easy_setopt(h,CURLOPT_USERAGENT,"MEATLOAF/x16emu (X16; native)");
    curl_easy_setopt(h,CURLOPT_WRITEFUNCTION,receive);
    curl_easy_setopt(h,CURLOPT_WRITEDATA,&discard);
    curl_easy_setopt(h,CURLOPT_NOPROGRESS,0L);
    curl_easy_setopt(h,CURLOPT_XFERINFOFUNCTION,progress);
    curl_easy_setopt(h,CURLOPT_XFERINFODATA,&j);
    CURLcode rc=curl_easy_perform(h);
    long status_code=0;
    curl_easy_getinfo(h,CURLINFO_RESPONSE_CODE,&status_code);
    char *location=nullptr;
    curl_easy_getinfo(h,CURLINFO_REDIRECT_URL,&location);
    if(location) target=location;
    curl_easy_cleanup(h);
    if(rc!=CURLE_OK) throw std::runtime_error(curl_easy_strerror(rc));
    if(status_code<300||status_code>=400||!http_url(target))
        throw std::runtime_error("ML short code not found or invalid redirect");
    if(!suffix.empty()&&suffix.front()=='/')
        target=join_remote(target,suffix.substr(1));
    // Reject redirects back to the resolver for non-read requests.
    if(j.method!="GET"&&j.method!="HEAD") {
        auto origin=[](const std::string &url) {
            return lower(url.substr(0,url.find_first_of("/?#",url.find("://")+3)));
        };
        if(origin(target)==origin(ml_resolver))
            throw std::runtime_error("ML resolver is not a write destination");
    }
    return target;
}
void http_io(Job &j) {
    if (j.cancel || (readonly && j.method!="GET" && j.method!="HEAD"))
        throw std::runtime_error("Request prohibited");
    const std::string target=ml_url(j.name)?resolve_ml(j):j.name;
    CURL *h=curl_easy_init();
    if (!h) throw std::runtime_error("Cannot create HTTP handle");
    if(!set_portable_ca(h)) { curl_easy_cleanup(h); throw std::runtime_error("Cannot configure TLS CA bundle"); }
    curl_slist *list=nullptr;
    for (auto &s:j.request_headers) {
        curl_slist *next=curl_slist_append(list,s.c_str());
        if (!next) {
            curl_slist_free_all(list); curl_easy_cleanup(h);
            throw std::runtime_error("Cannot allocate HTTP header");
        }
        list=next;
    }
    curl_easy_setopt(h,CURLOPT_URL,target.c_str());
    curl_easy_setopt(h,CURLOPT_PROTOCOLS_STR,"http,https");
    curl_easy_setopt(h,CURLOPT_REDIR_PROTOCOLS_STR,"http,https");
    // Redirect only safe/read requests. No replay of writes on redirect.
    curl_easy_setopt(h,CURLOPT_FOLLOWLOCATION,j.method=="GET"||j.method=="HEAD"?1L:0L);
    curl_easy_setopt(h,CURLOPT_MAXREDIRS,5L);
    curl_easy_setopt(h,CURLOPT_CONNECTTIMEOUT_MS,4000L);
    curl_easy_setopt(h,CURLOPT_TIMEOUT_MS,10000L);
    curl_easy_setopt(h,CURLOPT_NOSIGNAL,1L);
    curl_easy_setopt(h,CURLOPT_USERAGENT,"MEATLOAF/x16emu (X16; native)");
    curl_easy_setopt(h,CURLOPT_HTTPHEADER,list);
    curl_easy_setopt(h,CURLOPT_WRITEFUNCTION,receive);
    curl_easy_setopt(h,CURLOPT_WRITEDATA,&j.body);
    curl_easy_setopt(h,CURLOPT_HEADERFUNCTION,receive);
    curl_easy_setopt(h,CURLOPT_HEADERDATA,&j.headers);
    curl_easy_setopt(h,CURLOPT_NOPROGRESS,0L);
    curl_easy_setopt(h,CURLOPT_XFERINFOFUNCTION,progress);
    curl_easy_setopt(h,CURLOPT_XFERINFODATA,&j);
    if (j.method=="HEAD") curl_easy_setopt(h,CURLOPT_NOBODY,1L);
    else if (j.method=="POST" || j.method=="PUT") {
        curl_easy_setopt(h,CURLOPT_POSTFIELDS,j.input.data());
        curl_easy_setopt(h,CURLOPT_POSTFIELDSIZE_LARGE,curl_off_t(j.input.size()));
        if (j.method=="PUT") curl_easy_setopt(h,CURLOPT_CUSTOMREQUEST,"PUT");
    }
    CURLcode rc=curl_easy_perform(h);
    curl_easy_getinfo(h,CURLINFO_RESPONSE_CODE,&j.http_status);
    curl_slist_free_all(list); curl_easy_cleanup(h);
    if (rc!=CURLE_OK) {
        j.http_status=rc==CURLE_COULDNT_RESOLVE_HOST?-2:-1;
        j.body.clear(); j.headers.clear();
        throw std::runtime_error(curl_easy_strerror(rc));
    }
}
void work() {
    for (;;) {
        Task j;
        {
            std::unique_lock<std::mutex> lock(mutex);
            cv.wait(lock,[]{return stopping||!queue.empty();});
            if (queue.empty()) return;
            j=queue.front(); queue.pop_front(); active=j;
        }
        try {
            if (j->cancel) throw std::runtime_error("Canceled");
            if (j->kind==HTTP) http_io(*j); else local_io(*j);
        } catch (const std::exception &e) { j->error=e.what(); }
        j->done.store(true,std::memory_order_release);
        { std::lock_guard<std::mutex> lock(mutex); active.reset(); }
    }
}
Task submit(Channel &c) {
    auto j=std::make_shared<Job>();
    j->kind=c.kind; j->name=c.name; j->method=c.method;
    j->input=c.buffer; j->request_headers=c.headers; j->replace=c.replace;
    {
        std::lock_guard<std::mutex> lock(mutex);
        if (queue.size()>=16) { j->error="Queue full"; j->done=true; }
        else queue.push_back(j);
    }
    cv.notify_one(); return j;
}
bool done(const Task &j) { return j && j->done.load(std::memory_order_acquire); }
bool failed_write(const Task &j) { return !j->error.empty() || (j->kind==HTTP && (j->http_status<200||j->http_status>=300)); }
bool poll_writes() {
    bool pending=false;
    for (auto i=writes.begin();i!=writes.end();) {
        if (!done(*i)) { pending=true; ++i; continue; }
        if (failed_write(*i)) { not_ready(); write_failed=true; }
        i=writes.erase(i);
    }
    return pending;
}
void new_view(Channel &c,View v) {
    c.view=v; c.prepared=false; c.pos=0; c.output.clear();
}
void full_line(Channel &c, const std::string &raw) {
    std::string s=from_pet(raw);
    auto at=s.find(' ');
    std::string op=lower(s.substr(0,at));
    std::string arg=at==std::string::npos?"":s.substr(at+1);
    if (op=="m") {
        arg=lower(arg);
        if (arg=="get") c.method="GET";
        else if(arg=="head") c.method="HEAD";
        else if(arg=="post") c.method="POST";
        else if(arg=="put") c.method="PUT";
        else { syntax(); return; }
        if (readonly && (c.method=="POST"||c.method=="PUT")) protected_disk();
    } else if(op=="h"||op=="h+") {
        auto colon=arg.find(':');
        if (colon==std::string::npos || !colon || arg.find('\r')!=std::string::npos || arg.find('\n')!=std::string::npos || c.headers.size()>=64) { syntax(); return; }
        if (op=="h") {
            auto name=lower(arg.substr(0,colon));
            c.headers.erase(std::remove_if(c.headers.begin(),c.headers.end(),[&](auto &h){return lower(h.substr(0,h.find(':')))==name;}),c.headers.end());
        }
        c.headers.push_back(arg);
    } else if(op=="b"||op=="b+") {
        if (op=="b") c.buffer.clear();
        if(c.buffer.size()+arg.size()>limit) { c.overflow=true; syntax(); return; }
        c.buffer+=arg;
    } else if(op=="s") {
        if(c.overflow || (c.job&&!done(c.job))) { not_ready(); return; }
        if(readonly && (c.method=="POST"||c.method=="PUT")) { protected_disk(); return; }
        c.job=submit(c); new_view(c,BODY);
    } else if(op=="status") new_view(c,STATUS);
    else if(op=="r-h") new_view(c,HEADERS);
    else if(op=="r-b") new_view(c,BODY);
    else if(op=="c") {
        if(c.job&&!done(c.job)) { not_ready(); return; }
        c.job.reset(); c.method="GET"; c.headers.clear(); c.buffer.clear(); c.overflow=false; new_view(c,BODY);
    } else { syntax(); return; }
}
void command(const std::string &raw) {
    std::string s=from_pet(raw);
    if (lower(s)=="i" || lower(s)=="ui") { ok(); return; }
    if (lower(s).rfind("cd:",0)==0) {
        std::string path=s.substr(3);
        if (http_url(path)||valid_ml(path)) { base_url=path; folder.clear(); ok(); }
        else if(path=="/"||path=="//") { folder.clear(); base_url.clear(); ok(); }
        else if(path=="..") {
            if(!base_url.empty()) {
                auto start=ml_url(base_url)?3:base_url.find("://")+3;
                auto first=base_url.find('/',start);
                auto query=base_url.find_first_of("?#");
                if(query!=std::string::npos) base_url.resize(query);
                while(base_url.size()>start&&base_url.back()=='/') base_url.pop_back();
                auto last=base_url.rfind('/');
                if(first!=std::string::npos&&last>=first&&last<base_url.size()) base_url.resize(last);
            } else folder=fs::u8path(folder).parent_path().u8string();
            ok();
        }
        else if(path.find("..")==std::string::npos && path.find(':')==std::string::npos && path.find('\\')==std::string::npos && !fs::u8path(path).is_absolute()) {
            if(!base_url.empty()) base_url=join_remote(base_url,path);
            else folder=(fs::u8path(folder)/fs::u8path(path)).u8string();
            ok();
        } else syntax();
    } else syntax();
}
} // namespace

extern "C" bool meatloaf_backend_start(const char *local,const char *url,bool ro) {
    try {
        if (local && *local) {
            root=fs::canonical(fs::u8path(local));
            if(!fs::is_directory(root)) return false;
        }
        if (url && *url) { base_url=url; if(!http_url(base_url)&&!valid_ml(base_url)) return false; }
        // Explicit host-only override permits offline loopback conformance tests.
        const char *resolver=std::getenv("X16EMU_MEATLOAF_RESOLVER");
        ml_resolver=resolver&&*resolver?resolver:"https://api.meatloaf.cc/?";
        if(!http_url(ml_resolver)||ml_resolver.back()!='?') return false;
        if (curl_global_init(CURL_GLOBAL_DEFAULT)!=CURLE_OK) return false;
        load_portable_ca();
        readonly=ro; stopping=false; worker=std::thread(work); started=true; ok(); return true;
    } catch (...) { return false; }
}
extern "C" void meatloaf_backend_reset() {
    if (!started) return;
    for(auto &c:channels) { if(c.job&&!done(c.job)) c.job->cancel=true; c=Channel{}; }
    ok();
}
extern "C" bool meatloaf_backend_shutdown() {
    if(!started) return true;
    for(auto &c:channels) if(c.job&&!done(c.job)) c.job->cancel=true;
    { std::lock_guard<std::mutex> lock(mutex); stopping=true; }
    cv.notify_all(); worker.join();
    poll_writes(); started=false; return !write_failed;
}
extern "C" void meatloaf_open_channel(unsigned n,const char *raw) {
    auto &c=channels[n];
    if(c.job&&!done(c.job)) c.job->cancel=true;
    c=Channel{};
    if(n==15) { c.mode=COMMAND; if(*raw) command(raw); return; }
    std::string name=from_pet(raw);
    if(name.empty()) { syntax(); return; }
    bool absolute=remote_url(name);
    if(ml_url(name)&&!valid_ml(name)) { syntax(); return; }
    bool directory=name=="$";
    c.replace=name[0]=='@';
    if(c.replace) name.erase(0,1);
    if(!absolute) {
        auto comma=name.find(',');
        if(comma!=std::string::npos) {
            std::string tail=lower(name.substr(comma));
            if(tail.find(",w")!=std::string::npos || tail.find(",a")!=std::string::npos) c.mode=WRITE;
            else if(tail.find(",r")!=std::string::npos) c.mode=READ;
            name.resize(comma);
        }
    }
    if (absolute || !base_url.empty()) {
        c.kind=HTTP;
        c.name=absolute?name:directory?base_url:join_remote(base_url,name);
        if(c.mode==NONE) c.mode=n==0?READ:n==1?WRITE:FULL;
    } else {
        c.kind=directory?DIRECTORY:FILE_READ;
        c.name=directory?folder:(fs::u8path(folder)/fs::u8path(name)).u8string();
        if(c.mode==NONE) c.mode=n==1?WRITE:READ;
        if(c.mode==WRITE) c.kind=FILE_WRITE;
    }
    if(c.mode==WRITE) {
        if(readonly) { protected_disk(); c.mode=NONE; return; }
        c.method="POST";
        if (c.kind==HTTP) c.headers.push_back("Content-Type: application/octet-stream");
    } else if(c.mode==READ) c.job=submit(c);
    ok();
}
extern "C" void meatloaf_close_channel(unsigned n) {
    auto &c=channels[n];
    if(c.mode==WRITE && !c.overflow) {
        poll_writes();
        if(writes.size()>=16) { write_failed=true; not_ready(); }
        else writes.push_back(submit(c));
    } else if(c.job&&!done(c.job) && c.mode!=FULL) c.job->cancel=true;
    c=Channel{};
}
extern "C" void meatloaf_write_byte(unsigned n,uint8_t byte) {
    auto &c=channels[n];
    if(c.mode==FULL||n==15) {
        if(byte==13||byte==10) {
            if(c.overflow) { syntax(); c.line.clear(); return; }
            if(!c.line.empty()) { if(n==15) command(c.line); else full_line(c,c.line); c.line.clear(); }
        } else if(c.line.size()<line_limit) c.line+=char(byte);
        else c.overflow=true;
    } else if(c.mode==WRITE) {
        if(c.buffer.size()<limit) c.buffer+=char(byte);
        else { c.overflow=true; write_failed=true; syntax(); }
    }
}
extern "C" void meatloaf_end_write(unsigned n) {
    auto &c=channels[n];
    if(n==15 && !c.line.empty() && !c.overflow) { command(c.line); c.line.clear(); }
}
extern "C" int meatloaf_peek_byte(unsigned n,uint8_t *byte,bool *last) {
    auto &c=channels[n];
    if(n==15) {
        if(poll_writes()) return 0;
        if(!c.prepared) { c.output=status; c.prepared=true; c.pos=0; }
    } else {
        if(!c.job && c.mode==FULL) c.job=submit(c);
        if(!c.job) return -1;
        if(!done(c.job)) return 0;
        if(!c.prepared) {
            auto &j=*c.job;
            if(c.view==STATUS) c.output=std::to_string(j.http_status)+"\r";
            else if(c.view==HEADERS) {
                // Remove the HTTP status line and translate CRLF to CR.
                auto e=j.headers.find("\r\n");
                if(e!=std::string::npos) for(size_t i=e+2;i<j.headers.size();i++) if(j.headers[i]!='\n') c.output+=j.headers[i];
            } else if(j.error.empty()&&(c.mode==FULL||j.kind!=HTTP||(j.http_status>=200&&j.http_status<300))) c.output=j.body;
            else if(j.kind==FILE_READ) set_status("62,FILE NOT FOUND,00,00\r");
            else not_ready();
            c.prepared=true;
        }
    }
    if(c.pos>=c.output.size()) return -1;
    *byte=uint8_t(c.output[c.pos]); *last=c.pos+1==c.output.size(); return 1;
}
extern "C" void meatloaf_consume_byte(unsigned n) {
    auto &c=channels[n];
    if(c.pos<c.output.size()) ++c.pos;
    if(n==15 && c.pos>=c.output.size()) ok();
}
#else
extern "C" bool meatloaf_backend_start(const char*,const char*,bool) { return false; }
extern "C" void meatloaf_backend_reset() {}
extern "C" bool meatloaf_backend_shutdown() { return true; }
extern "C" void meatloaf_open_channel(unsigned,const char*) {}
extern "C" void meatloaf_close_channel(unsigned) {}
extern "C" void meatloaf_write_byte(unsigned,uint8_t) {}
extern "C" void meatloaf_end_write(unsigned) {}
extern "C" int meatloaf_peek_byte(unsigned,uint8_t*,bool*) { return -1; }
extern "C" void meatloaf_consume_byte(unsigned) {}
#endif
