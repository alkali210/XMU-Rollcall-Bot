package app.kedian.mobile;

import java.util.*;
import java.io.*;
import java.math.*;
import org.json.*;
import okhttp3.*;

public class Check {
    static int checks;
    static void verify(boolean ok,String label){
        if(!ok)throw new AssertionError(label);
        checks++;
    }
    static JSONObject row(int id,int kind){
        return Store.obj("course_id",70,"rollcall_id",id,"course_title","测试课程","status","absent",
                "is_expired",false,"is_number",kind==1,"is_radar",kind==2);
    }
    static String start(String value){
        return "42/schoolTimeTable,[\"number_rollcall_start\",{\"rollcall_id\":11,\"course_id\":70,\"number_code\":\""+value+"\"}]";
    }
    static String stop="42/schoolTimeTable,[\"instructor_stop_rollcall\",{\"rollcall_id\":11,\"course_id\":70}]";
    static final JSONObject spot=Store.obj("lat",24.3,"lon",118.0);
    static class Fake extends Api implements Engine.Events{
        List<Rules.Item> live=new ArrayList<>();
        Rules.CodeCache cache=new Rules.CodeCache();
        int[] attendance={1,40};
        int submissions,countQueries,reads;
        boolean terminate,loseResponse,move,emptyLocation;
        int fail;
        long now=100;
        String code;
        JSONObject point;
        List<String> log=new ArrayList<>();
        Fake(){super("session=example");}
        void live(JSONObject... rows)throws Exception{
            live=Rules.items(Store.obj("rollcalls",new JSONArray(Arrays.asList(rows))));
        }
        @Override List<Rules.Item> active(){reads++;return live;}
        @Override int[] counts(String id){
            countQueries++;
            if(terminate)cache.receive(stop,now);
            if(move)cache.receive(start("0137"),now);
            return attendance;
        }
        @Override void answer(Rules.Item it,String c,JSONObject p,String d)throws IOException{
            submissions++;code=c;point=p;
            if(loseResponse)throw new IOException("offline");
            if(fail>0)throw new Api.Problem(fail,0);
        }
        public long now(){return now;}
        public boolean stopped(){return false;}
        public void event(String s,String msg,int level){log.add(s+" "+msg);}
        public JSONObject locate(){return emptyLocation?null:spot;}
        Engine make(String wait,boolean auto,int radar){
            return new Engine(this,cache,this,"device",wait,auto,radar,new JSONArray().put(spot).put(Store.obj("lat",24.4,"lon",118.1)));
        }
    }
    static void checkRules()throws Exception{
        verify(Rules.code("0000")&&!Rules.code(1234)&&!Rules.code("００００")&&!Rules.code("1234\n"),"only ASCII");
        verify(Rules.id(0).isEmpty()&&Rules.id(true).isEmpty()&&Rules.id("038").isEmpty()&&Rules.id(8L).equals("8"),"id");
        verify(Rules.threshold("10%",41)==5,"ceil");
        verify(Rules.threshold("0.5%",10)==1&&Rules.threshold("3",100)==3,"wait");
        verify(Rules.waitValue(" 10.00％ ").equals("10%")&&Rules.waitValue("0%").equals("0"),"normalization");
        for(String s:new String[]{"-2","0.5","99.999%","101%","null","5m","1e3",""}){
            try{Rules.waitValue(s);throw new AssertionError("accepted invalid wait");}catch(IllegalArgumentException good){checks++;}
        }
        int[] count=Rules.counts(Store.obj("data",Store.obj("student_rollcalls",new JSONArray()
                .put(Store.obj("status","on_call")).put(Store.obj("rollcall_status","on_call_fine")).put(Store.obj("updated_at",55)))));
        verify(count[0]==1&&count[1]==3,"only positive signed count");
        verify(Rules.counts(Store.obj("student_rollcalls",new JSONArray().put(1)))==null,"bad counts");
        verify(Rules.point(-90,180)&&!Rules.point(91,0)&&!Rules.point(Double.NaN,0)&&!Rules.point(0,Double.POSITIVE_INFINITY),"coords");
        verify(Rules.backoff(1)==5&&Rules.backoff(4)==40&&Rules.backoff(5)==60&&Rules.backoff(10)==60,"backoff");
        Rules.CodeCache c=new Rules.CodeCache();
        verify(!c.receive("invalid",1)&&!c.receive(start("123"),1)&&!c.receive(start("1234").replace("70","-1"),1),"ignore junk");
        verify(c.receive(start("0058"),200)&&"0058".equals(c.read("70/11",201))&&c.read("71/11",201)==null,"match");
        verify(c.receive(start("0001"),300)&&c.read("70/11",1800200)==null,"no extending expiry");
        verify(c.receive(stop,1801000)&&!c.receive(start("0123"),1802000),"stop");
        verify(c.receive(start("0123"),4000000),"tombstone expiry");
        verify(!c.receive(start("1234").replace("schoolTimeTable","chat"),4000001),"namespace");
        String login=new Api.Sso().loginUrl();
        verify(login.startsWith(Api.IDP)&&login.contains("state=")&&login.contains("code_challenge_method=S256")&&!login.contains("code_verifier"),"SSO request");
        verify(!new Api("demo=a=b; two=y").http.followRedirects(),"redirects off");
    }
    static void cases()throws Exception{
        Fake f=new Fake(); f.live(row(11,1));Engine e=f.make("10%",true,0);
        e.tick();verify(f.submissions==0 && e.rows.get(0).canSend,"missing code");
        f.cache.receive(start("0123"),100);e.tick();verify(e.quick&&e.rows.get(0).waiting&&f.submissions==0,"wait");
        f.move=true;f.attendance[0]=4;e.tick();verify(f.submissions==1&&"0137".equals(f.code),"latest code");
        e.tick();verify(f.submissions==1&&!e.rows.get(0).canSend,"dedup");
        f.live(row(11,1).put("status","on_call_fine"));e.tick();verify(e.rows.get(0).status.equals("已签到"),"confirmed");
        f.live(row(11,1));e.tick();verify(f.submissions==1,"stale list");
        verify(!f.log.toString().contains("0137"),"redact");
        f=new Fake();f.live(row(11,1));e=f.make("1",true,0);f.terminate=true;f.cache.receive(start("1234"),99);e.tick();
        verify(f.submissions==0,"stop while waiting");
        f=new Fake();f.live(row(11,1),row(12,2),row(13,3));e=f.make("0",false,0);
        f.cache.receive(start("1234"),99);e.tick();verify(f.submissions==0&&e.rows.size()==3&&!e.rows.get(2).canSend,"manual + QR");
        Engine.Action manual=new Engine.Action(f.live.get(0),false,"0007",null);
        verify(e.request(manual)&&!e.request(manual),"dedup user action");
        e.tick();verify(f.submissions==1&&"0007".equals(f.code),"leading zeros");
        e.request(new Engine.Action(f.live.get(1),false,null,spot));e.tick();
        verify(f.submissions==2&&f.point==spot,"manual location");
        f=new Fake(); f.live(row(11,1));e=f.make("0",true,0);
        e.request(new Engine.Action(f.live.get(0),false,"4000",null));f.live();e.tick();verify(f.submissions==0,"gone before send");
        f=new Fake(); f.live(row(11,1).put("is_expired",true),row(12,2).put("is_expired",true));
        e=f.make("0",true,1);f.cache.receive(start("0123"),99);e.tick();verify(f.submissions==0,"expired");
        f=new Fake(); f.live(row(15,2));e=f.make("9",true,1);e.tick();f.now=300200;e.tick();
        verify(f.submissions==0&&!e.rows.get(0).waiting,"wait timeout");
        e.tick();e.request(new Engine.Action(f.live.get(0),true,null,null));e.tick();
        verify(f.submissions==1&&f.point==spot,"skip wait");
        f=new Fake(); f.live(row(11,2));f.emptyLocation=true;e=f.make("0",true,1);e.tick();verify(f.submissions==0&&e.rows.get(0).canSend,"no fix");
        f=new Fake();f.live(row(11,2));e=f.make("0",true,2);f.fail=422;e.tick();f.fail=0;e.tick();e.tick();
        verify(f.submissions==2&&f.point.optDouble("lat")==24.4,"saved list");
        f=new Fake();f.live(row(11,1));e=f.make("0",true,0);f.cache.receive(start("0000"),99);f.loseResponse=true;
        try{e.tick();throw new AssertionError();}catch(IOException ok){checks++;}
        f.loseResponse=false;e.tick();verify(f.submissions==1&&e.rows.get(0).canSend,"uncertain result");
        f=new Fake();f.live(row(11,1).put("course_id",77));e=f.make("0",true,0);f.cache.receive(start("0011"),99);e.tick();
        verify(f.submissions==0,"wrong course");
    }

    // Application interceptors return local fixtures. No network or school account is involved.
    static void httpFixtures()throws Exception{
        Api.Sso f=new Api.Sso();
        List<Request> seen=new ArrayList<>();
        OkHttpClient mock=Api.client().newBuilder().addInterceptor(chain->{
            Request req=chain.request();seen.add(req);
            String path=req.url().encodedPath();
            int status=200;
            Response.Builder res=new Response.Builder().protocol(Protocol.HTTP_1_1).request(req).message("fixture");
            String data="{}";
            if(path.endsWith("/token")){
                res.addHeader("Set-Cookie","IDP=discard; Secure; Path=/");data="{\"access_token\":\"fixture\"}";
            }else if(path.equals("/api/login")){
                res.addHeader("Set-Cookie","SID=one; Secure; HttpOnly; Path=/");
            }else if(path.equals("/api/profile")){
                data="{\"id\":89,\"name\":\"tester\"}";res.addHeader("Set-Cookie","SID=two; Secure; HttpOnly; Path=/");
            }else if(path.equals("/api/radar/rollcalls")){
                data=Store.obj("rollcalls",new JSONArray().put(row(11,1)).put(row(12,2))).toString();
            }else if(path.endsWith("student_rollcalls")){
                data="{\"student_rollcalls\":[{\"rollcall_status\":\"on_call_fine\"}]}";
            }else if(path.endsWith("answer_number_rollcall")||path.endsWith("/answer")){
                data="{\"success\":true}";
            }else if(path.endsWith("/auth")){
                status=302;res.header("Location","https://invalid.example/");
            }else if(path.endsWith("/throttle")){
                status=429;res.header("Retry-After","80");
            }else if(path.endsWith("/form")){
                data="<html>Login</html>";
            }else throw new AssertionError(path);
            return res.code(status).body(ResponseBody.create(Api.JSON,data)).build();
        }).build();
        Api client=new Api("",mock);
        client.login(f,"auth-fixture");
        verify(seen.get(0).url().toString().equals(Api.IDP+"token")&&seen.get(0).header("Cookie")==null,"code endpoint scope");
        verify(text(seen.get(0)).contains("code_verifier="+f.verifier),"PKCE correlation");
        verify(seen.get(1).url().toString().equals(Api.BASE+"/api/login?login=access_token"),"login");
        verify(!text(seen.get(1)).contains("auth-fixture")&&text(seen.get(1)).contains("fixture"),"token exchange");
        verify(client.cookie().equals("SID=one"),"cookie filter");
        verify(client.profile().getInt("id")==89&&seen.get(2).header("Cookie").equals("SID=one"),"profile");
        List<Rules.Item> items=client.active();
        verify(items.size()==2&&seen.get(3).header("Cookie").equals("SID=two"),"cookie rotation");
        verify(client.counts("11")[0]==1,"attendance");
        client.answer(items.get(0),"0038",null,"test-id");
        client.answer(items.get(1),null,spot,"test-id");
        Request a=seen.get(5),b=seen.get(6);
        verify(a.url().encodedPath().equals("/api/rollcall/11/answer_number_rollcall")&&a.method().equals("PUT")
            &&"0038".equals(new JSONObject(text(a)).getString("numberCode")),"number payload");
        verify(b.url().encodedPath().equals("/api/rollcall/12/answer")&&b.method().equals("PUT")
            &&24.3==new JSONObject(text(b)).getDouble("latitude")&&new JSONObject(text(b)).isNull("heading"),"position payload");
        verify(!text(b).contains("access_token")&&!text(b).contains("numberCode"),"payload isolation");
        try{client.get("/auth");throw new AssertionError();}catch(Api.Problem e){verify(e.auth&&e.status==302,"no redirects");}
        try{client.get("/form");throw new AssertionError();}catch(Api.Problem e){verify(e.auth,"html login");}
        try{client.get("/throttle");throw new AssertionError();}catch(Api.Problem e){verify(e.retry&&e.retryAfter==80,"rate limit");}
        client.close();
        try{client.profile();throw new AssertionError();}catch(InterruptedIOException ok){verify(seen.size()==10,"no network after close");}
    }
    static String text(Request r)throws IOException{
        okio.Buffer buf=new okio.Buffer();r.body().writeTo(buf);return buf.readUtf8();
    }

    public static void main(String[] args)throws Exception{
        checkRules();cases();httpFixtures();
        System.out.println("Passed "+checks+" offline checks.");
    }
}
