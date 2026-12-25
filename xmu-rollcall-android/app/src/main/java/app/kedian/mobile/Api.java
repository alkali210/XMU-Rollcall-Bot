package app.kedian.mobile;

import java.io.*;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.nio.charset.StandardCharsets;
import java.security.*;
import okhttp3.*;
import org.json.*;

class Api {
    static final String BASE="https://lnt.xmu.edu.cn";
    static final String IDP="https://c-identity.xmu.edu.cn/auth/realms/xmu/protocol/openid-connect/";
    static final String CALLBACK="https://c-mobile.xmu.edu.cn/identity-web-login-callback?_h5=true";
    static final MediaType JSON=MediaType.get("application/json; charset=utf-8");
    static final class Problem extends IOException {
        final int status;
        final boolean auth,retry;
        final int retryAfter;
        Problem(int status,int seconds){
            super("HTTP "+status);
            this.status=status;retryAfter=seconds;
            auth=(status>=300 && status<400)||status==401||status==403;
            retry=status==408 || status==429 || status==500||status==502||status==503||status==504;
        }
    }
    static class Sso {
        static String random(){
            byte[] bytes=new byte[32];new SecureRandom().nextBytes(bytes);
            return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        }
        final String state=random(),verifier=random();
        String loginUrl(){
            try{
                String challenge=Base64.getUrlEncoder().withoutPadding().encodeToString(MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.US_ASCII)));
                return HttpUrl.get(IDP+"auth").newBuilder().addQueryParameter("scope","openid").addQueryParameter("response_type","code")
                    .addQueryParameter("client_id","TronClassH5").addQueryParameter("redirect_uri",CALLBACK)
                    .addQueryParameter("state",state).addQueryParameter("code_challenge",challenge)
                    .addQueryParameter("code_challenge_method","S256").build().toString();
            }catch(NoSuchAlgorithmException e){throw new AssertionError(e);}
        }
    }
    final OkHttpClient http;
    static OkHttpClient client(){return new OkHttpClient.Builder().connectTimeout(10,TimeUnit.SECONDS).readTimeout(18,TimeUnit.SECONDS)
                .callTimeout(28,TimeUnit.SECONDS).followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false).build();}
    volatile boolean stopped;
    private final Map<String,String> cookies=new LinkedHashMap<>();
    Api(String initial){this(initial,client());}
    Api(String initial,OkHttpClient transport){
        this.http=transport;
        if(initial!=null)for(String s:initial.split(";")){
            int pos=s.indexOf('=');
            if(pos>0)cookies.put(s.substring(0,pos).trim(),s.substring(pos+1).trim());
        }
    }
    synchronized String cookie(){
        StringJoiner j=new StringJoiner("; ");
        for(Map.Entry<String,String> e:cookies.entrySet())j.add(e.getKey()+"="+e.getValue());
        return j.toString();
    }
    private synchronized void absorb(Response r){
        HttpUrl u=r.request().url();
        if(!"lnt.xmu.edu.cn".equals(u.host()))return;
        for(Cookie c:Cookie.parseAll(u,r.headers())){
            if(!c.matches(HttpUrl.get(BASE+"/api/profile")))continue;
            if(c.expiresAt()<=System.currentTimeMillis())cookies.remove(c.name());
            else cookies.put(c.name(),c.value());
        }
    }
    void close(){stopped=true;http.dispatcher().cancelAll();http.connectionPool().evictAll();}
    Request.Builder request(String path){
        return new Request.Builder().url(BASE+path).header("Accept","application/json, text/plain, */*")
            .header("Referer",BASE+"/").header("Origin",BASE).header("Cookie",cookie());
    }
    static int after(Response r){
        try{return Math.max(0,Integer.parseInt(r.header("Retry-After","0")));}catch(Exception e){return 0;}
    }
    private JSONObject exchange(Request req,boolean submit)throws IOException,JSONException {
        if(stopped)throw new InterruptedIOException();
        Call c=http.newCall(req);
        if(stopped){c.cancel();throw new InterruptedIOException();}
        try(Response r=c.execute()){
            if(stopped)throw new InterruptedIOException();
            absorb(r);
            if(r.code()!=200)throw new Problem(r.code(),after(r));
            ResponseBody rb=r.body();
            if(rb==null)throw new IOException();
            if(rb.contentLength()>4194304L||rb.source().request(4194305))throw new IOException();
            String body=rb.string().trim();
            if(body.startsWith("<"))throw new Problem(401,0);
            if(submit){
                if(body.startsWith("{")){
                    JSONObject o=new JSONObject(body);
                    if(!o.optBoolean("success",true)||(!o.isNull("error") && !"false".equals(o.optString("error")) && !o.optString("error").isEmpty()))
                        throw new Problem(422,0);
                }else if("false".equalsIgnoreCase(body))throw new Problem(422,0);
                return new JSONObject();
            }
            return new JSONObject(body);
        }
    }
    void login(Sso flow,String code)throws Exception{
        RequestBody form=new FormBody.Builder().add("client_id","TronClassH5").add("grant_type","authorization_code")
            .add("code",code).add("code_verifier",flow.verifier).add("redirect_uri",CALLBACK).add("scope","openid").build();
        JSONObject o=exchange(new Request.Builder().url(IDP+"token").post(form).build(),false);
        String token=o.getString("access_token");
        String data=Store.obj("access_token",token,"org_id",1).toString();
        exchange(request("/api/login?login=access_token").post(RequestBody.create(JSON,data)).build(),true);
    }
    JSONObject get(String path)throws IOException,JSONException{return exchange(request(path).get().build(),false);}
    JSONObject profile()throws IOException,JSONException {
        JSONObject p=get("/api/profile");
        if(Rules.id(p.opt("id")).isEmpty()||cookie().isEmpty())throw new Problem(401,0);
        return p;
    }
    List<Rules.Item> active()throws IOException,JSONException{return Rules.items(get("/api/radar/rollcalls"));}
    int[] counts(String id)throws IOException,JSONException {
        return Rules.counts(get("/api/rollcall/"+id+"/student_rollcalls"));
    }
    void answer(Rules.Item item,String code,JSONObject position,String device)throws IOException,JSONException {
        if(!item.pending)throw new IllegalArgumentException();
        JSONObject body;String action;
        if(item.kind==Rules.NUMBER && Rules.code(code)){
            action="answer_number_rollcall";body=Store.obj("deviceId",device,"numberCode",code);
        }else if(item.kind==Rules.RADAR && position!=null && Rules.point(position.optDouble("lat"),position.optDouble("lon"))){
            action="answer";body=Store.obj("deviceId",device,"latitude",position.getDouble("lat"),"longitude",position.getDouble("lon"),
                "accuracy",position.optDouble("accuracy",35),"altitude",position.optDouble("altitude",0),
                "altitudeAccuracy",JSONObject.NULL,"speed",JSONObject.NULL,"heading",JSONObject.NULL);
        }else throw new IllegalArgumentException();
        exchange(request("/api/rollcall/"+item.rid+"/"+action).put(RequestBody.create(JSON,body.toString())).build(),true);
    }
}
