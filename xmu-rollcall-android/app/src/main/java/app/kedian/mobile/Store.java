package app.kedian.mobile;

import android.content.*;
import android.security.keystore.*;
import android.util.Base64;
import java.security.KeyStore;
import java.nio.charset.StandardCharsets;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.GCMParameterSpec;
import org.json.*;

/** The application's only durable state is one private, authenticated ciphertext. */
final class Store {
    static final String ALIAS="kedian-session-v1";
    static Store instance;
    static synchronized Store get(Context c){
        if(instance==null)instance=new Store(c.getApplicationContext());
        return instance;
    }
    static final class Account {
        final String id,name,cookies,wait;
        Account(JSONObject a){
            id=a.optString("id");name=a.optString("name","厦大账号");cookies=a.optString("cookies");wait=a.optString("wait","10%");
        }
    }
    static JSONObject obj(Object... pairs){
        JSONObject o=new JSONObject();
        try{for(int i=0;i<pairs.length;i+=2)o.put((String)pairs[i],pairs[i+1]);}catch(JSONException e){throw new IllegalArgumentException(e);}
        return o;
    }
    private final SharedPreferences pref;
    private JSONObject data=new JSONObject();
    private SecretKey key;
    boolean readError,writeError;
    private Store(Context ctx){
        pref=ctx.getSharedPreferences("vault",Context.MODE_PRIVATE);
        try{
            KeyStore ks=KeyStore.getInstance("AndroidKeyStore");ks.load(null);
            if(!ks.containsAlias(ALIAS)){
                KeyGenerator g=KeyGenerator.getInstance("AES","AndroidKeyStore");
                g.init(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_ENCRYPT|KeyProperties.PURPOSE_DECRYPT)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256).build());
                key=g.generateKey();
            }else key=(SecretKey)ks.getKey(ALIAS,null);
            if(pref.contains("body")){
                byte[] iv=Base64.decode(pref.getString("iv",""),Base64.NO_WRAP);
                Cipher c=Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.DECRYPT_MODE,key,new GCMParameterSpec(128,iv));
                data=new JSONObject(new String(c.doFinal(Base64.decode(pref.getString("body",""),Base64.NO_WRAP)),StandardCharsets.UTF_8));
            }
        }catch(Exception e){readError=true;}
    }
    private void save(){save(false);}
    private void save(boolean sync){
        try{
            Cipher c=Cipher.getInstance("AES/GCM/NoPadding");c.init(Cipher.ENCRYPT_MODE,key);
            byte[] out=c.doFinal(data.toString().getBytes(StandardCharsets.UTF_8));
            SharedPreferences.Editor e=pref.edit().putString("iv",Base64.encodeToString(c.getIV(),Base64.NO_WRAP))
                .putString("body",Base64.encodeToString(out,Base64.NO_WRAP));
            if(sync)writeError=!e.commit();
            else{e.apply();writeError=false;}
        }catch(Exception e){writeError=true;}
    }
    synchronized void set(String k,Object value){
        try{data.put(k,value);}catch(JSONException e){throw new IllegalArgumentException(e);}
        save();
    }
    synchronized String str(String k,String d){return data.optString(k,d);}
    synchronized int num(String k,int d){return data.optInt(k,d);}
    synchronized boolean yes(String k,boolean d){return data.optBoolean(k,d);}
    private JSONArray array(String key){
        JSONArray a=data.optJSONArray(key);return a==null?new JSONArray():a;
    }
    synchronized ArrayList<Account> users(){
        ArrayList<Account> res=new ArrayList<>();JSONArray all=array("users");
        for(int i=0;i<all.length();i++)res.add(new Account(all.optJSONObject(i)));
        return res;
    }
    synchronized Account current(){
        String id=str("now","");
        for(Account a:users()) if(a.id.equals(id))return a;
        return null;
    }
    synchronized void storeUser(String id,String name,String cookie,String wait){
        JSONArray list=new JSONArray();
        for(Account a:users()){
            if(a.id.equals(id)){if(wait==null)wait=a.wait;}
            else list.put(obj("id",a.id,"name",a.name,"cookies",a.cookies,"wait",a.wait));
        }
        list.put(obj("id",id,"name",name,"cookies",cookie,"wait",wait==null?str("defaultWait","10%"):wait));
        try{data.put("users",list);}catch(JSONException ignored){}
        set("now",id);
    }
    synchronized void remove(String id){
        JSONArray a=array("users");
        for(int i=a.length()-1;i>=0;i--) if(a.optJSONObject(i).optString("id").equals(id))a.remove(i);
        data.remove("events"+id);
        if(str("now","").equals(id)){
            try{data.put("now",a.length()>0?a.optJSONObject(0).optString("id"):"");}
            catch(JSONException ignored){}
        }
        // Account deletion must survive immediate process death.
        save(true);
    }
    synchronized JSONArray places(){
        try{return new JSONArray(array("places").toString());}catch(JSONException e){return new JSONArray();}
    }
    synchronized ArrayList<JSONObject> history(){
        Account a=current();ArrayList<JSONObject> list=new ArrayList<>();
        if(a!=null){
            JSONArray arr=array("events"+a.id);
            for(int i=arr.length()-1;i>=0;i--)list.add(arr.optJSONObject(i));
        }
        return list;
    }
    synchronized void log(String id,String title,String detail,int level){
        JSONArray a=array("events"+id);
        a.put(obj("time",System.currentTimeMillis(),"title",title,"detail",detail,"level",level));
        while(a.length()>120)a.remove(0);
        set("events"+id,a);
    }
}
