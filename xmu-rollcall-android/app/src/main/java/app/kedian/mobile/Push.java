package app.kedian.mobile;

import okhttp3.*;
import org.json.*;
import android.os.SystemClock;
import java.util.concurrent.*;

final class Push {
    private final Api api;
    private final Runnable wake;
    final Rules.CodeCache codes=new Rules.CodeCache();
    private final ScheduledExecutorService timer=Executors.newSingleThreadScheduledExecutor();
    private WebSocket socket;
    private volatile boolean ended;
    private boolean opened,joined;
    volatile String status="连接中";
    private long last,timeout;
    private int delay=30;
    Push(Api api,Runnable signal){this.api=api;wake=signal;}
    void open(){
        timer.execute(this::connect);
        timer.scheduleAtFixedRate(this::watchdog,10,10,TimeUnit.SECONDS);
    }
    private synchronized void watchdog(){
        if(socket!=null && SystemClock.elapsedRealtime()-last>timeout)fail(socket,null);
    }
    private synchronized void connect(){
        if(ended || api.stopped)return;
        status="连接中";opened=false;joined=false;
        last=SystemClock.elapsedRealtime();timeout=30000;
        socket=api.http.newWebSocket(api.request("/socket.io/?EIO=4&transport=websocket").build(),new WebSocketListener(){
            @Override public void onMessage(WebSocket w,String text){packet(w,text);}
            @Override public void onClosed(WebSocket w,int code,String reason){fail(w,null);}
            @Override public void onClosing(WebSocket w,int code,String reason){fail(w,null);}
            @Override public void onFailure(WebSocket w,Throwable t,Response response){fail(w,response);}
        });
    }
    private synchronized void fail(WebSocket w,Response r){
        if(ended || socket!=w)return;
        socket=null;w.cancel();
        int wait=delay;
        if(r!=null && (r.code()==403 || r.code()==429 || r.code()==401))
            wait=Math.max(300,Api.after(r));
        delay=Math.min(300,delay*2);
        status="断开 · 等待重连";
        timer.schedule(this::connect,wait,TimeUnit.SECONDS);
    }
    private synchronized void packet(WebSocket w,String msg){
        if(ended||socket!=w)return;
        if(msg.length()>262144){fail(w,null);return;}
        last=SystemClock.elapsedRealtime();
        if(msg.startsWith("0")&&!opened){
            try{
                JSONObject h=new JSONObject(msg.substring(1));
                long ping=h.optLong("pingInterval",25000),expire=h.optLong("pingTimeout",20000);
                if(ping<=0||expire<=0)throw new JSONException("bad heartbeat");
                timeout=Math.max(30000,Math.min(120000,ping+expire+10000));opened=true;
                w.send("40"+Rules.NS+",");
            }catch(JSONException e){fail(w,null);}
        }else if(msg.equals("2"))w.send("3");
        else if(opened && (msg.equals("40"+Rules.NS)||msg.startsWith("40"+Rules.NS+","))){
            joined=true;delay=30;status="已连接";
        }else if(msg.equals("1")||msg.startsWith("41"+Rules.NS)||msg.startsWith("44"+Rules.NS)){
            if(msg.startsWith("44"))delay=300;
            fail(w,null);
        }else if(joined && codes.receive(msg,last))wake.run();
    }
    synchronized void stop(){
        ended=true;timer.shutdownNow();
        if(socket!=null){
            if(joined)socket.send("41"+Rules.NS+",");
            socket.cancel();socket=null;
        }
    }
}
