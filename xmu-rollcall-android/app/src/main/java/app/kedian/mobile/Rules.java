package app.kedian.mobile;

import java.util.*;
import java.math.*;
import org.json.*;

/** Shared between the Android service and offline tests. */
final class Rules {
    static final int NUMBER=1, RADAR=2, QR=3;
    static final String NS="/schoolTimeTable";
    static String id(Object value) {
        if (!(value instanceof String || value instanceof Integer || value instanceof Long)) return "";
        String s=value.toString();
        return s.matches("[1-9][0-9]{0,19}") ? s : "";
    }
    static boolean code(Object s){return s instanceof String && ((String)s).matches("[0-9]{4}");}
    static boolean point(double lat,double lon){return Math.abs(lat)<=90 && Math.abs(lon)<=180;}
    static String waitValue(String value) {
        String s=value.trim().replace('％','%');
        if (s.matches("0|[1-9][0-9]{0,4}")) return s;
        if(s.matches("[0-9]{1,3}(\\.[0-9]{1,2})?%")){
            BigDecimal n=new BigDecimal(s.substring(0,s.length()-1));
            if(n.signum()==0) return "0";
            if(n.compareTo(new BigDecimal("100"))<=0) return n.stripTrailingZeros().toPlainString()+"%";
        }
        throw new IllegalArgumentException();
    }
    static int threshold(String wait,int total) {
        if(!wait.endsWith("%"))return Integer.parseInt(wait);
        return new BigDecimal(wait.substring(0,wait.length()-1)).multiply(BigDecimal.valueOf(total))
            .movePointLeft(2).setScale(0,RoundingMode.CEILING).intValueExact();
    }
    static String waitLabel(String w){return w.equals("0")?"立即提交":w.endsWith("%")?"等待 "+w+" 签到":"等待 "+w+" 人签到";}
    static int[] counts(JSONObject body){
        for(int depth=0;body!=null && depth<5;depth++,body=body.optJSONObject("data")){
            JSONArray list=body.optJSONArray("student_rollcalls");
            if(list==null)continue;
            if(list.length()==0) return null;
            int count=0;
            for(int i=0;i<list.length();i++){
                JSONObject r=list.optJSONObject(i);
                if(r==null)return null;
                if("on_call_fine".equalsIgnoreCase(r.optString("rollcall_status")))count++;
            }
            return new int[]{count,list.length()};
        }
        return null;
    }
    static final class Item {
        final String title,course,rid,key;
        final int kind;
        final boolean expired,signed,pending;
        Item(JSONObject o) {
            title=o.optString("course_title","未命名课程").replace('\n',' ').trim();
            course=id(o.opt("course_id")); rid=id(o.opt("rollcall_id"));key=course+"/"+rid;
            kind=o.optBoolean("is_radar")?RADAR:o.optBoolean("is_number")?NUMBER:QR;
            expired=o.optBoolean("is_expired",true);
            String state=o.optString("status","");
            signed="on_call_fine".equals(state)||"on_call".equals(state)||"on_call_fine".equals(o.optString("rollcall_status"));
            pending=!expired && !signed && "absent".equals(state) && !rid.isEmpty();
        }
        String type(){return kind==RADAR?"雷达签到":kind==NUMBER?"数字签到":"二维码签到";}
    }
    static List<Item> items(JSONObject response)throws JSONException {
        JSONArray array=response.getJSONArray("rollcalls");
        Map<String,Item> result=new LinkedHashMap<>();
        for(int i=0;i<array.length();i++){
            JSONObject entry=array.optJSONObject(i);
            if(entry==null)continue;
            Item it=new Item(entry);
            if(!it.rid.isEmpty())result.put(it.key,it);
        }
        return new ArrayList<>(result.values());
    }
    static int backoff(int failure){return Math.min(60,5 << Math.min(4,Math.max(0,failure-1)));}
    static class CodeCache {
        static final long TTL=1800000;
        static class Key {
            final long until;
            final String value;
            Key(String code,long expiry){value=code;until=expiry;}
        }
        private final LinkedHashMap<String,Key> keys=new LinkedHashMap<>();
        private final LinkedHashMap<String,Long> closed=new LinkedHashMap<>();
        private void prune(long now){
            keys.values().removeIf(k->k.until<=now);
            closed.values().removeIf(until->until<=now);
        }
        synchronized void close(String key,long now) {
            prune(now);keys.remove(key);closed.put(key,now+TTL);
            if(closed.size()>100)closed.remove(closed.keySet().iterator().next());
        }
        synchronized boolean stopped(String key,long now){prune(now);return closed.containsKey(key);}
        synchronized String read(String key,long now){
            prune(now);Key k=keys.get(key);return k==null?null:k.value;
        }
        synchronized boolean receive(String packet,long now) {
            String prefix="42"+NS+",";
            if(!packet.startsWith(prefix)||packet.length()>262144)return false;
            try{
                JSONArray event=new JSONArray(packet.substring(prefix.length()));
                if(event.length()!=2)return false;
                JSONObject body=event.getJSONObject(1);
                String course=id(body.opt("course_id")),rid=id(body.opt("rollcall_id"));
                if(course.isEmpty() || rid.isEmpty())return false;
                String key=course+"/"+rid;
                if("instructor_stop_rollcall".equals(event.getString(0))){close(key,now);return true;}
                if(!"number_rollcall_start".equals(event.getString(0)) || !code(body.opt("number_code")) || stopped(key,now))return false;
                Key old=keys.get(key);
                keys.put(key,new Key(body.getString("number_code"),old==null?now+TTL:old.until));
                if(keys.size()>10)keys.remove(keys.keySet().iterator().next());
                return true;
            }catch(JSONException e){return false;}
        }
    }
}
