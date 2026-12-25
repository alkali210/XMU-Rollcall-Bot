package app.kedian.mobile;

import android.app.*;
import android.content.*;
import android.os.*;
import java.io.*;
import java.util.*;
import org.json.*;

/** Run only on a fresh test emulator. No HTTP requests leave the device. */
public class DeviceChecks extends Instrumentation {
    /** Exercise the production listener offline without ever opening a socket. */
    static void socketEvents()throws Exception{
        Api api=new Api("sid=dummy");
        java.util.concurrent.atomic.AtomicInteger wakes=new java.util.concurrent.atomic.AtomicInteger(0);
        Push listener=new Push(api,wakes::incrementAndGet);
        ArrayList<String> sent=new ArrayList<>();
        okhttp3.WebSocket socket=(okhttp3.WebSocket)java.lang.reflect.Proxy.newProxyInstance(DeviceChecks.class.getClassLoader(),new Class[]{okhttp3.WebSocket.class},
            (proxy,method,args)->{
                if("send".equals(method.getName())){sent.add((String)args[0]);return true;}
                if("cancel".equals(method.getName()))return null;
                throw new AssertionError("unexpected socket operation: "+method.getName());
            });
        java.lang.reflect.Field channel=Push.class.getDeclaredField("socket");channel.setAccessible(true);channel.set(listener,socket);
        java.lang.reflect.Method read=Push.class.getDeclaredMethod("packet",okhttp3.WebSocket.class,String.class);
        read.setAccessible(true);
        try{
            read.invoke(listener,socket,Check.start("0356"));
            Check.verify(wakes.get()==0,"no events before authentication");
            read.invoke(listener,socket,"0{\"pingInterval\":25000,\"pingTimeout\":20000}");
            read.invoke(listener,socket,"2");
            Check.verify(sent.equals(Arrays.asList("40/schoolTimeTable,","3")),"join and heartbeat");
            read.invoke(listener,socket,"40/schoolTimeTable,{}");
            read.invoke(listener,socket,Check.start("0356"));
            Check.verify(wakes.get()==1&&"0356".equals(listener.codes.read("70/11",SystemClock.elapsedRealtime())),"receive");
            read.invoke(listener,socket,Check.stop);
            Check.verify(wakes.get()==2&&listener.codes.read("70/11",SystemClock.elapsedRealtime())==null,"stop");
            read.invoke(listener,socket,Check.start("5678"));
            Check.verify(wakes.get()==2,"stop wins");
        }finally{listener.stop();api.close();}
        Check.verify(sent.size()==3&&sent.get(2).equals("41/schoolTimeTable,"),"leave");
    }
    @Override public void onCreate(Bundle args){super.onCreate(args);start();}
    @Override public void onStart(){
        Bundle result=new Bundle();boolean ok=false;
        try{
            Context c=getTargetContext();
            Store s=Store.get(c);
            if(!s.users().isEmpty()||s.places().length()!=0||WatchService.running!=null)
                throw new IllegalStateException("Requires an empty emulator app profile");
            Check.main(new String[0]);
            socketEvents();
            Check.verify(!s.readError,"keystore init");
            s.storeUser("901","local-user","sid=local-only","12%");
            s.log("901","sample-course","test-event",1);
            s.storeUser("902","second-test","sid=fixture","2");
            Check.verify(!s.writeError,"encrypt");
            Map<String,?> values=c.getSharedPreferences("vault",Context.MODE_PRIVATE).getAll();
            Check.verify(values.containsKey("iv")&&values.containsKey("body")&&!values.toString().contains("local-only")&&!values.toString().contains("sample-course"),"private ciphertext");
            Store.instance=null;
            s=Store.get(c);
            Check.verify(!s.readError&&s.current()!=null&&"902".equals(s.current().id)&&s.history().isEmpty(),"restore separate account");
            s.set("now","901");
            Check.verify(s.current().cookies.equals("sid=local-only")&&s.current().wait.equals("12%")&&s.history().size()==1,"restore profile and records");
            s.remove("901");s.remove("902");
            Check.verify(!s.writeError,"durable removal");
            Store.instance=null;
            Check.verify(Store.get(c).current()==null&&Store.get(c).users().isEmpty(),"delete sessions");
            result.putString("result","OK - "+Check.checks+" Android checks");ok=true;
        }catch(Throwable err){
            result.putString("failure",android.util.Log.getStackTraceString(err));
        }
        finish(ok?Activity.RESULT_OK:Activity.RESULT_CANCELED,result);
    }
}
